"""
Shared test setup: tests must never read or write the real data/ folder.

1. Before any backend module is imported, SENTINEL_DATA_DIR points at a
   throwaway temp folder, so even import-time paths in config are safe.
2. The autouse `data_dir` fixture then redirects every config path to the
   test's own tmp_path, so tests cannot see each other's files.
"""
import atexit
import os
import shutil
import sys
import tempfile

import pytest

BACKEND_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BACKEND_DIR)

_SESSION_DIR = tempfile.mkdtemp(prefix="sentinel-tests-")
atexit.register(shutil.rmtree, _SESSION_DIR, True)
os.environ["SENTINEL_DATA_DIR"] = _SESSION_DIR
os.environ.pop("SENTINEL_API_KEYS_FILE", None)
os.environ.pop("SENTINEL_CONTRACT_ADDRESS", None)

import config  # noqa: E402  (must come after SENTINEL_DATA_DIR is set)

# config attribute -> file name inside the data folder
_DATA_FILES = {
    "LOG_FILE": "logs.txt",
    "CHAIN_FILE": "hash_chain.json",
    "STATE_FILE": "hash_state.json",
    "PENDING_FILE": "pending_approvals.json",
    "AUDIT_FILE": "audit_log.jsonl",
    "FCM_TOKENS_FILE": "fcm_tokens.json",
    "CLOUD_SYNC_STATE_FILE": "cloud_sync_state.json",
    "DEPLOYMENT_FILE": "deployment.json",
    "ARCHIVE_DIR": "archive",
    "API_KEYS_FILE": "api_keys.json",
}


@pytest.fixture(autouse=True)
def data_dir(tmp_path, monkeypatch):
    """Point every config path at this test's tmp_path and return it."""
    data = tmp_path / "data"
    data.mkdir()
    monkeypatch.setenv("SENTINEL_DATA_DIR", str(data))
    monkeypatch.setattr(config, "DATA_DIR", str(data))
    for attr, name in _DATA_FILES.items():
        if hasattr(config, attr):
            monkeypatch.setattr(config, attr, str(data / name))
    return data


# ---- API test helpers (used by test_api_*.py; nothing here is autouse) -----------------

def fake_window(window_id, status="INTACT", anchored=True):
    """One window of the /api/status report, shaped as in docs/API.md."""
    return {
        "window_id": window_id, "status": status, "reason": f"test reason {status}",
        "timestamp": "2026-12-22T10:00:00Z", "window_start": "2026-12-22T09:00:00Z",
        "window_end": "2026-12-22T10:00:00Z", "num_lines": 4, "hash_version": 2,
        "sealed_hash": "a" * 64, "recomputed_hash": "b" * 64 if status == "TAMPERED" else "a" * 64,
        "anchored_hash": "a" * 64 if anchored else None, "anchored": anchored,
        "batch_id": 0 if anchored else None,
    }


def fake_report(windows=None, connected=True):
    """A verification_core.get_report() result, shaped as in docs/API.md."""
    windows = windows if windows is not None else [fake_window(0), fake_window(1, "TAMPERED")]
    summary = {"total": len(windows)}
    for key, status in (("intact", "INTACT"), ("tampered", "TAMPERED"),
                        ("missing", "MISSING"), ("pending_anchor", "PENDING_ANCHOR")):
        summary[key] = sum(1 for w in windows if w["status"] == status)
    return {
        "generated_at": "2026-12-22T10:00:00Z", "window_seconds": 3600,
        "chain": {"connected": connected, "chain_id": 31337 if connected else None,
                  "address": "0x" + "1" * 40 if connected else None,
                  "reason": None if connected else "Chain offline (test)"},
        "summary": summary, "windows": windows,
    }


@pytest.fixture
def report(monkeypatch):
    """Replace verification_core.get_report with a fake; tests may edit the dict."""
    import verification_core
    data = fake_report()
    monkeypatch.setattr(verification_core, "get_report", lambda: data, raising=False)
    return data


@pytest.fixture
def app_module():
    """dashboard_app with a fresh alert rate limiter and no Ollama/Firebase."""
    import dashboard_app
    dashboard_app.alerts.reset()
    return dashboard_app


@pytest.fixture
def client(app_module, monkeypatch):
    import ollama_explainer
    monkeypatch.setattr(ollama_explainer, "is_ollama_available", lambda: False)
    monkeypatch.setattr(app_module, "get_messaging", lambda: None)
    return app_module.app.test_client()


@pytest.fixture
def keys():
    """Throwaway keys for each role: {"viewer": key, "operator": key, "admin": key, "admin2": key}."""
    import api_auth
    return {
        "viewer": api_auth.add_principal("vera", "viewer"),
        "operator": api_auth.add_principal("otto", "operator"),
        "admin": api_auth.add_principal("alice", "admin"),
        "admin2": api_auth.add_principal("bob", "admin"),
    }


def auth(key):
    return {"X-API-Key": key}

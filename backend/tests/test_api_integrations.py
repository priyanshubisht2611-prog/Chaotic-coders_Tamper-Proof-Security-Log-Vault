"""Cloud sync, push notifications, alerts, AI explanations, demo gating, server config."""
import json
import os
import subprocess
import sys

import pytest

import cloud_db_sync
import config
import live_demo
import ollama_explainer
import start_tunnel
import state_io
from conftest import BACKEND_DIR, auth, fake_window

FAKE_TOKEN_A = "tokenA_" + "a" * 40
FAKE_TOKEN_B = "tokenB_" + "b" * 40
STALE_TOKEN = "stale_" + "s" * 40


# ---- cloud sync --------------------------------------------------------------------------

class FakeS3:
    def __init__(self, fail_windows=()):
        self.fail_windows = set(fail_windows)
        self.puts = []

    def put_object(self, **kwargs):
        if any(f"window_{w}_" in kwargs["Key"] for w in self.fail_windows):
            raise ConnectionError("upload failed")
        self.puts.append(kwargs)


@pytest.fixture
def chain():
    entries = [{"window_id": i, "window_hash": f"{i}" * 64, "num_lines": 3} for i in range(3)]
    state_io.write_json(config.CHAIN_FILE, entries)
    return entries


@pytest.fixture
def s3(monkeypatch):
    fake = FakeS3()
    monkeypatch.setattr(config, "S3_BUCKET", "test-bucket")
    monkeypatch.setattr(cloud_db_sync, "configuration_problem", lambda: None)
    monkeypatch.setattr(cloud_db_sync, "make_s3_client", lambda: fake)
    return fake


def test_cloud_sync_unconfigured_is_honest(client, keys, chain, monkeypatch):
    monkeypatch.setattr(config, "S3_BUCKET", None)
    resp = client.post("/api/cloud-sync", headers=auth(keys["operator"]))
    body = resp.get_json()
    assert resp.status_code == 503
    assert body == {"success": False, "configured": False,
                    "error": "Cloud sync is not configured (set SENTINEL_S3_BUCKET)"}
    assert not os.path.exists(config.CLOUD_SYNC_STATE_FILE)


def test_cloud_sync_uploads_once_then_skips(client, keys, chain, s3):
    first = client.post("/api/cloud-sync", headers=auth(keys["operator"])).get_json()
    assert first["success"] and first["configured"]
    assert (first["synced"], first["skipped"], first["failed"]) == (3, 0, 0)
    assert s3.puts[0]["ServerSideEncryption"] == "AES256"
    second = client.post("/api/cloud-sync", headers=auth(keys["operator"])).get_json()
    assert (second["synced"], second["skipped"], second["failed"]) == (0, 3, 0)
    assert len(s3.puts) == 3


def test_failed_upload_is_not_marked_synced(chain, s3):
    s3.fail_windows = {1}
    result = cloud_db_sync.sync_to_cloud()
    assert (result["synced"], result["failed"]) == (2, 1)
    assert "window 1" in result["errors"][0]
    s3.fail_windows = set()
    retry = cloud_db_sync.sync_to_cloud()
    assert (retry["synced"], retry["skipped"]) == (1, 2)


def test_changed_hash_is_reuploaded_and_flagged(chain, s3):
    cloud_db_sync.sync_to_cloud()
    chain[0]["window_hash"] = "f" * 64
    state_io.write_json(config.CHAIN_FILE, chain)
    result = cloud_db_sync.sync_to_cloud()
    assert result["synced"] == 1 and result["hash_changed"] == [0]
    keys = [p["Key"] for p in s3.puts]
    assert len(set(keys)) == 4          # the first copy is never overwritten


def test_configuration_problem_without_bucket(monkeypatch):
    monkeypatch.setattr(config, "S3_BUCKET", None)
    assert cloud_db_sync.configuration_problem() == cloud_db_sync.NOT_CONFIGURED
    assert cloud_db_sync.start_background_sync() is None


# ---- push notifications ---------------------------------------------------------------------

class FakeMessaging:
    """Stands in for firebase_admin.messaging."""

    def __init__(self, stale=()):
        self.stale = set(stale)
        self.sent = []

    def Message(self, token, **kwargs):
        return {"token": token, **kwargs}

    def Notification(self, **kw):
        return kw

    WebpushConfig = WebpushNotification = WebpushFCMOptions = Notification

    def send(self, message):
        if message["token"] in self.stale:
            raise Exception("Requested entity was not found (registration-token-not-registered)")
        self.sent.append(message["token"])


@pytest.fixture
def messaging(app_module, monkeypatch):
    fake = FakeMessaging(stale={STALE_TOKEN})
    monkeypatch.setattr(app_module, "get_messaging", lambda: fake)
    return fake


def _register(client, key, token):
    return client.post("/api/register-fcm-token", headers=auth(key), json={"token": token})


def test_register_token_is_saved_atomically_and_deduplicated(client, keys):
    assert _register(client, keys["operator"], FAKE_TOKEN_A).status_code == 200
    assert _register(client, keys["operator"], FAKE_TOKEN_A).get_json()["registered_count"] == 1
    assert json.loads(open(config.FCM_TOKENS_FILE, encoding="utf-8").read()) == [FAKE_TOKEN_A]
    assert _register(client, keys["operator"], "bad token!").status_code == 400
    assert _register(client, keys["viewer"], FAKE_TOKEN_B).status_code == 403


def test_targeted_send_never_wipes_the_token_store(client, keys, messaging):
    for tok in (FAKE_TOKEN_A, FAKE_TOKEN_B, STALE_TOKEN):
        _register(client, keys["operator"], tok)
    resp = client.post("/api/send-alert", headers=auth(keys["operator"]),
                       json={"token": STALE_TOKEN, "title": "t", "body": "b"})
    body = resp.get_json()
    assert body["sent"] == 0 and body["pruned"] == 1
    # only the stale token was removed; the others survive on disk
    assert json.loads(open(config.FCM_TOKENS_FILE, encoding="utf-8").read()) == [FAKE_TOKEN_A, FAKE_TOKEN_B]


def test_broadcast_send_reaches_all_and_prunes_stale(client, keys, messaging):
    for tok in (FAKE_TOKEN_A, STALE_TOKEN, FAKE_TOKEN_B):
        _register(client, keys["operator"], tok)
    body = client.post("/api/send-alert", headers=auth(keys["operator"]), json={}).get_json()
    assert body["sent"] == 2 and body["pruned"] == 1
    assert sorted(messaging.sent) == sorted([FAKE_TOKEN_A, FAKE_TOKEN_B])


def test_send_alert_to_unregistered_token_is_404(client, keys, messaging):
    resp = client.post("/api/send-alert", headers=auth(keys["operator"]), json={"token": FAKE_TOKEN_A})
    assert resp.status_code == 404


def test_send_alert_without_firebase_says_so(client, keys):
    resp = client.post("/api/send-alert", headers=auth(keys["operator"]), json={})
    assert resp.status_code == 503 and resp.get_json()["fcm_available"] is False


def test_fcm_status(client, keys):
    _register(client, keys["operator"], FAKE_TOKEN_A)
    body = client.get("/api/fcm-status", headers=auth(keys["viewer"])).get_json()
    assert body == {"success": True, "fcm_available": False, "registered_devices": 1}


# ---- breach / risk alerts ----------------------------------------------------------------------

def test_breach_alert_only_for_server_confirmed_breaches(client, keys, report, messaging):
    _register(client, keys["operator"], FAKE_TOKEN_A)
    op = auth(keys["operator"])
    assert client.post("/api/breach-alert", json={"window_id": 1}).status_code == 401
    assert client.post("/api/breach-alert", headers=op, json={"window_id": 0}).status_code == 409  # INTACT
    assert client.post("/api/breach-alert", headers=op, json={"window_id": 99}).status_code == 404
    assert client.post("/api/breach-alert", headers=op, json={"window_id": "1"}).status_code == 400

    first = client.post("/api/breach-alert", headers=op, json={"window_id": 1, "kind": "x"}).get_json()
    assert first["sent"] == 1 and first["deduped"] is False
    again = client.post("/api/breach-alert", headers=op, json={"window_id": 1, "kind": "other"}).get_json()
    assert again["deduped"] is True and messaging.sent == [FAKE_TOKEN_A]


def test_alert_gate_dedups_rate_limits_and_prunes(app_module):
    now = [0.0]
    gate = app_module.AlertGate(cooldown=60, max_per_minute=3, clock=lambda: now[0])
    assert gate.admit(["a"]) == (["a"], None)
    assert gate.admit(["a"]) == ([], app_module.DUPLICATE)
    assert gate.admit(["b"])[1] is None and gate.admit(["c", "a"]) == (["c"], None)
    # rate limited: the key is reported as fresh but NOT marked as sent
    assert gate.admit(["d"]) == (["d"], app_module.RATE_LIMITED)
    now[0] = 61.0
    assert gate.admit(["a", "d"]) == (["a", "d"], None)
    assert set(gate._last_sent) == {"a", "d"}      # expired keys were pruned


def _write_log(lines):
    with open(config.LOG_FILE, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")


def _many_high_risk_users(n):
    """n users, each with a brute-force burst (=> HIGH score and one detection)."""
    return [f"[2026-12-22 10:00:0{i}] AUTH_FAILURE user=u{u} ip=198.51.100.{u}"
            for u in range(n) for i in range(6)]


def test_risk_alerts_use_server_scores(client, keys, messaging):
    _register(client, keys["operator"], FAKE_TOKEN_A)
    _write_log([f"[2026-12-22 10:00:0{i}] AUTH_FAILURE user=admin ip=203.0.113.7" for i in range(6)])
    body = client.post("/api/risk-alerts", headers=auth(keys["operator"])).get_json()
    assert body["detections"] == 1 and len(body["alerted"]) == 2    # the user + the attack
    assert body["sent"] == 1 and messaging.sent == [FAKE_TOKEN_A]   # ONE batched push
    repeat = client.post("/api/risk-alerts", headers=auth(keys["operator"])).get_json()
    assert repeat["alerted"] == [] and repeat["duplicates"] == 2 and repeat["sent"] == 0


def test_many_risks_are_one_push_and_nothing_is_silently_dropped(client, keys, messaging):
    _register(client, keys["operator"], FAKE_TOKEN_A)
    _write_log(_many_high_risk_users(12))
    body = client.post("/api/risk-alerts", headers=auth(keys["operator"])).get_json()
    assert body["high_risk_users"] == 12 and body["detections"] == 12
    assert len(body["alerted"]) == 24 and body["rate_limited"] == 0
    assert messaging.sent == [FAKE_TOKEN_A]


def test_risk_alert_flood_cannot_suppress_a_breach_alert(client, keys, report, messaging, app_module):
    """Review finding: risk and breach alerts shared one budget, so >10 risk
    alerts silenced a real TAMPERED alert and reported it as 'deduped'."""
    _register(client, keys["operator"], FAKE_TOKEN_A)
    op = auth(keys["operator"])
    for n in range(app_module.alerts.risk_gate.max_per_minute + 2):
        _write_log(_many_high_risk_users(n + 1))           # a new user each time => fresh keys
        client.post("/api/risk-alerts", headers=op)
    last = client.post("/api/risk-alerts", headers=op).get_json()
    assert last["rate_limited"] > 0 and last["alerted"] == []
    for _ in range(app_module.alerts.manual_gate.max_per_minute + 1):   # and a manual flood
        client.post("/api/send-alert", headers=op, json={"title": f"t{_}"})
    body = client.post("/api/breach-alert", headers=op, json={"window_id": 1}).get_json()
    assert body["sent"] == 1 and body["deduped"] is False and body["rate_limited"] is False


def test_breach_rate_limit_is_reported_as_rate_limited_not_deduped(client, keys, report, messaging,
                                                                    app_module, monkeypatch):
    _register(client, keys["operator"], FAKE_TOKEN_A)
    monkeypatch.setattr(app_module.alerts.breach_gate, "max_per_minute", 1)
    report["windows"] = [fake_window(1, "TAMPERED"), fake_window(2, "TAMPERED")]
    op = auth(keys["operator"])
    assert client.post("/api/breach-alert", headers=op, json={"window_id": 1}).get_json()["sent"] == 1
    body = client.post("/api/breach-alert", headers=op, json={"window_id": 2}).get_json()
    assert body["rate_limited"] is True and body["deduped"] is False and body["sent"] == 0


def test_manual_alert_rate_limit_is_429(client, keys, messaging, app_module, monkeypatch):
    _register(client, keys["operator"], FAKE_TOKEN_A)
    monkeypatch.setattr(app_module.alerts.manual_gate, "max_per_minute", 1)
    op = auth(keys["operator"])
    assert client.post("/api/send-alert", headers=op, json={"title": "a"}).status_code == 200
    again = client.post("/api/send-alert", headers=op, json={"title": "a"})
    assert again.status_code == 429 and again.get_json()["deduped"] is True
    other = client.post("/api/send-alert", headers=op, json={"title": "b"})
    assert other.status_code == 429 and other.get_json()["rate_limited"] is True


# ---- AI investigation ------------------------------------------------------------------------------

def test_ai_investigate_works_with_chain_offline(client, keys, report):
    report["chain"] = {"connected": False, "chain_id": None, "address": None, "reason": "offline"}
    report["windows"] = [fake_window(0), fake_window(1, "TAMPERED", anchored=False),
                         fake_window(2, "PENDING_ANCHOR", anchored=False)]
    body = client.get("/api/ai-investigate", headers=auth(keys["viewer"])).get_json()
    assert body["success"] is True
    assert [i["window_id"] for i in body["investigations"]] == [1, 2]
    tampered = body["investigations"][0]
    assert tampered["source"] == "rule_based" and tampered["model"] is None
    assert "local seal" in tampered["explanation"] and "anchored on the blockchain" not in tampered["explanation"]


def test_ai_investigate_single_window(client, keys, report):
    body = client.get("/api/ai-investigate?window_id=1", headers=auth(keys["viewer"])).get_json()
    assert body["window_id"] == 1 and body["status"] == "TAMPERED"
    assert body["source"] == "rule_based" and body["explanation"]
    assert client.get("/api/ai-investigate?window_id=42", headers=auth(keys["viewer"])).status_code == 404
    assert client.get("/api/ai-investigate?window_id=x", headers=auth(keys["viewer"])).status_code == 400


def test_ai_investigate_uses_ollama_when_available(client, keys, report, monkeypatch):
    monkeypatch.setattr(ollama_explainer, "is_ollama_available", lambda: True)
    monkeypatch.setattr(ollama_explainer, "ask_ollama", lambda prompt: "LLM says: line edited.")
    monkeypatch.setattr(config, "OLLAMA_MODEL", "test-model")
    body = client.get("/api/ai-investigate?window_id=1", headers=auth(keys["viewer"])).get_json()
    assert body["source"] == "ollama" and body["model"] == "test-model"


def _count_ollama(monkeypatch, answer):
    calls = {"available": 0, "generate": 0}

    def available():
        calls["available"] += 1
        return True

    def generate(prompt):
        calls["generate"] += 1
        return answer
    monkeypatch.setattr(ollama_explainer, "is_ollama_available", available)
    monkeypatch.setattr(ollama_explainer, "ask_ollama", generate)
    return calls


def test_failing_ollama_is_tried_once_per_request(client, keys, report, monkeypatch):
    """Review finding: failures did not use up the LLM budget, so 20 tampered
    windows meant 20 x (1.5 s probe + 30 s timeout) in one request."""
    report["windows"] = [fake_window(i, "TAMPERED") for i in range(20)]
    calls = _count_ollama(monkeypatch, None)
    body = client.get("/api/ai-investigate", headers=auth(keys["viewer"])).get_json()
    assert len(body["investigations"]) == 20
    assert {i["source"] for i in body["investigations"]} == {"rule_based"}
    assert calls == {"available": 1, "generate": 1}


def test_working_ollama_is_capped_per_request(client, keys, report, monkeypatch, app_module):
    report["windows"] = [fake_window(i, "TAMPERED") for i in range(20)]
    calls = _count_ollama(monkeypatch, "LLM text")
    body = client.get("/api/ai-investigate", headers=auth(keys["viewer"])).get_json()
    sources = [i["source"] for i in body["investigations"]]
    assert sources.count("ollama") == app_module.MAX_LLM_EXPLANATIONS
    assert calls == {"available": 1, "generate": app_module.MAX_LLM_EXPLANATIONS}


def test_no_ollama_probe_when_nothing_needs_it(client, keys, report, monkeypatch):
    report["windows"] = [fake_window(0), fake_window(1, "PENDING_ANCHOR", anchored=False)]
    calls = _count_ollama(monkeypatch, "LLM text")
    client.get("/api/ai-investigate", headers=auth(keys["viewer"]))
    assert calls == {"available": 0, "generate": 0}


def test_ollama_failure_falls_back_to_rules(monkeypatch):
    monkeypatch.setattr(ollama_explainer, "is_ollama_available", lambda: True)
    monkeypatch.setattr(ollama_explainer, "ask_ollama", lambda prompt: None)
    result = ollama_explainer.explain_window(fake_window(3, "MISSING"))
    assert result["source"] == "rule_based" and "deleted evidence" in result["explanation"]


def test_ollama_uses_config_url_and_timeout(monkeypatch):
    seen = {}

    class Resp:
        status_code = 200

        def raise_for_status(self):
            pass

        def json(self):
            return {"response": "<think>hmm</think> Explained."}

    def fake_post(url, json=None, timeout=None):
        seen.update(url=url, model=json["model"], timeout=timeout)
        return Resp()
    monkeypatch.setattr(config, "OLLAMA_URL", "http://127.0.0.1:9")
    monkeypatch.setattr(config, "OLLAMA_MODEL", "m")
    monkeypatch.setattr(ollama_explainer.requests, "post", fake_post)
    assert ollama_explainer.ask_ollama("p") == "Explained."
    assert seen == {"url": "http://127.0.0.1:9/api/generate", "model": "m",
                    "timeout": ollama_explainer.REQUEST_TIMEOUT_SECONDS}


# ---- simulate-attack demo gating ---------------------------------------------------------------------

@pytest.fixture
def tamper_calls(monkeypatch):
    calls = []

    def fake_tamper(window_id=None):
        calls.append(window_id)
        if window_id == 99:
            raise ValueError("No INTACT window can be tampered")
        return {"window_id": 3 if window_id is None else window_id, "line_index": 2}
    monkeypatch.setattr(live_demo, "tamper_window", fake_tamper, raising=False)
    return calls


def test_simulate_attack_is_404_outside_demo_mode(client, keys, tamper_calls, monkeypatch):
    monkeypatch.setattr(config, "DEMO_MODE", False)
    resp = client.post("/api/simulate-attack", headers=auth(keys["admin"]), json={})
    assert resp.status_code == 404 and tamper_calls == []


def test_simulate_attack_in_demo_mode(client, keys, tamper_calls, monkeypatch):
    monkeypatch.setattr(config, "DEMO_MODE", True)
    assert client.post("/api/simulate-attack", json={}).status_code == 401
    assert client.post("/api/simulate-attack", headers=auth(keys["viewer"]), json={}).status_code == 403
    resp = client.post("/api/simulate-attack", headers=auth(keys["operator"]), json={"window_id": 2})
    assert resp.get_json() == {"success": True, "window_id": 2, "line_index": 2}
    assert client.post("/api/simulate-attack", headers=auth(keys["operator"]), json={}).get_json()["window_id"] == 3
    assert client.post("/api/simulate-attack", headers=auth(keys["operator"]),
                       json={"window_id": 99}).status_code == 409
    assert client.post("/api/simulate-attack", headers=auth(keys["operator"]),
                       json={"window_id": "2"}).status_code == 400
    assert tamper_calls == [2, None, 99]


# ---- server configuration ---------------------------------------------------------------------------

def test_startup_warnings(app_module, monkeypatch):
    monkeypatch.setattr(config, "FLASK_DEBUG", True)
    monkeypatch.setattr(config, "API_HOST", "0.0.0.0")
    text = " ".join(app_module.startup_warnings())
    assert "No API keys" in text and "debugger" in text and "0.0.0.0" in text


def test_defaults_are_safe():
    code = "import config; print(config.API_HOST, config.FLASK_DEBUG, config.DEMO_MODE)"
    env = {k: v for k, v in os.environ.items() if k not in ("SENTINEL_HOST", "SENTINEL_DEBUG", "SENTINEL_DEMO_MODE")}
    out = subprocess.run([sys.executable, "-c", code], cwd=BACKEND_DIR, env=env,
                         capture_output=True, text=True, check=True).stdout.split()
    assert out == ["127.0.0.1", "False", "False"]


def test_tunnel_refuses_with_debug_or_without_keys(monkeypatch, capsys):
    monkeypatch.setattr(config, "FLASK_DEBUG", True)
    problems = start_tunnel.preflight_problems()
    assert any("DEBUG" in p for p in problems) and any("No API keys" in p for p in problems)
    assert start_tunnel.main(["--yes"]) == 1
    assert "PUBLIC EXPOSURE WARNING" in capsys.readouterr().out


def test_tunnel_needs_confirmation(monkeypatch, keys, capsys):
    monkeypatch.setattr(config, "FLASK_DEBUG", False)
    assert start_tunnel.preflight_problems() == []
    assert start_tunnel.main([]) == 2


def test_server_import_survives_a_cp1252_pipe(data_dir):
    """Importing and starting output must not raise UnicodeEncodeError on Windows pipes."""
    code = ("import dashboard_app; dashboard_app.use_utf8_console(); "
            "print('ok \\u26a0'); dashboard_app.log.warning('ok \\u2713')")
    env = dict(os.environ, PYTHONIOENCODING="cp1252", SENTINEL_DATA_DIR=str(data_dir))
    proc = subprocess.run([sys.executable, "-c", code], cwd=BACKEND_DIR, env=env, capture_output=True)
    assert proc.returncode == 0, proc.stderr.decode("utf-8", "replace")


@pytest.mark.parametrize("name", ["dashboard_app.py", "manage_keys.py", "start_tunnel.py",
                                  "api_auth.py", "audit_trail.py", "dual_custody.py",
                                  "behavior_scoring.py", "cloud_db_sync.py", "ollama_explainer.py"])
def test_backend_sources_are_ascii(name):
    """No emoji in log/print messages: they crashed cp1252 consoles before."""
    with open(os.path.join(BACKEND_DIR, name), "rb") as f:
        f.read().decode("ascii")

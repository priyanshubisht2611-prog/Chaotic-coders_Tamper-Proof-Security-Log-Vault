"""
Shared helpers for the core tests (test_core_*.py). No tests live here.

The `vault` fixture points SENTINEL_DATA_DIR at a fresh temporary folder and
reloads config plus the core modules, so every test gets its own empty vault
and never touches the real data/ folder. It needs no conftest.py: test files
import it with `from test_core_support import vault, FakeChain`.
"""
import importlib
import os
import sys
import types

import pytest

BACKEND_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BACKEND_DIR not in sys.path:
    sys.path.insert(0, BACKEND_DIR)

import chain_client  # noqa: E402  (needs the sys.path line above)
import state_io  # noqa: E402
import vault_hash  # noqa: E402

# Modules that read config at import time, in dependency order.
RELOADED = ["config", "hash_windows", "verification_core", "verify", "live_demo", "log_generator"]


def reload_core():
    mods = {}
    for name in RELOADED:
        mods[name] = importlib.reload(importlib.import_module(name))
    return mods


class FakeChain(chain_client.ChainClient):
    """In-memory stand-in for the LogVault contract, implementing the
    chain_client.ChainClient interface. Hashes come back with a 0x prefix, like
    web3 does, to prove the verifier normalises them."""

    chain_id = 31337
    address = "0x000000000000000000000000000000000000fake"

    def __init__(self):
        self.anchors = {}        # window_id -> (hex hash, batch_id)
        self.batches = []
        self.fail_checks = False

    def anchored_batches(self):
        return list(self.batches)

    def next_window_id(self):
        return max(self.anchors, default=-1) + 1

    def anchor_pending(self, chain_entries):
        """Like the real client: pending windows must continue the anchored
        sequence (next id, linked to the last anchored hash), else ChainError."""
        new = sorted((e for e in chain_entries if e["window_id"] not in self.anchors),
                     key=lambda e: e["window_id"])
        if not new:
            return {"anchored": [], "batch_id": None, "tx_hash": None}
        expected_id = self.next_window_id()
        expected_prev = self.batches[-1]["last_window_hash"] if self.batches else vault_hash.GENESIS_HASH
        for e in new:
            if e["window_id"] != expected_id:
                raise chain_client.ChainError(f"expects window {expected_id} next, got {e['window_id']}")
            if e["previous_hash"] != expected_prev:
                raise chain_client.ChainError(f"window {e['window_id']} does not link to the previous window hash")
            expected_id, expected_prev = expected_id + 1, e["window_hash"]
        batch_id = len(self.batches)
        for e in new:
            self.anchors[e["window_id"]] = (e["window_hash"], batch_id)
        ids = [e["window_id"] for e in new]
        self.batches.append({"batch_id": batch_id, "first_window_id": min(ids),
                             "last_window_id": max(ids), "merkle_root": "00" * 32,
                             "anchored_at": 0, "anchored_by": "0xtest",
                             "last_window_hash": new[-1]["window_hash"]})
        return {"anchored": ids, "batch_id": batch_id, "tx_hash": "0x" + "ab" * 32}

    def check_windows(self, window_hashes):
        if self.fail_checks:
            raise chain_client.ChainError("RPC connection refused")
        out = {}
        for wid, h in window_hashes.items():
            if wid in self.anchors:
                anchored, batch = self.anchors[wid]
                state = chain_client.MATCH if anchored == h else chain_client.MISMATCH
                out[wid] = {"state": state, "batch_id": batch, "anchored_hash": "0x" + anchored}
            else:
                out[wid] = {"state": chain_client.NOT_ON_CHAIN, "batch_id": None, "anchored_hash": None}
        for wid, (anchored, batch) in self.anchors.items():
            if wid not in window_hashes:
                out[wid] = {"state": chain_client.MISSING_LOCALLY, "batch_id": batch,
                            "anchored_hash": "0x" + anchored}
        return out


@pytest.fixture
def vault(tmp_path, monkeypatch):
    """A fresh, isolated vault. Offline by default; call v.use_chain() for a FakeChain."""
    data_dir = tmp_path / "data"
    old_env = os.environ.get("SENTINEL_DATA_DIR")
    os.environ["SENTINEL_DATA_DIR"] = str(data_dir)
    try:
        mods = reload_core()
        monkeypatch.setattr(chain_client, "get_client", lambda: (None, "chain offline in this test"))

        v = types.SimpleNamespace(data_dir=str(data_dir), **mods)

        def use_chain(fake=None):
            fake = fake or FakeChain()
            monkeypatch.setattr(chain_client, "get_client", lambda: (fake, None))
            return fake

        def add_lines(*lines):
            for line in lines:
                state_io.append_line(mods["config"].LOG_FILE, line)

        def statuses():
            return [(w["window_id"], w["status"]) for w in mods["verification_core"].get_report()["windows"]]

        v.use_chain = use_chain
        v.add_lines = add_lines
        v.statuses = statuses
        yield v
    finally:
        if old_env is None:
            os.environ.pop("SENTINEL_DATA_DIR", None)
        else:
            os.environ["SENTINEL_DATA_DIR"] = old_env
        reload_core()


def seal(v, *lines):
    """Append lines and seal them as one window; returns the chain entry."""
    v.add_lines(*lines)
    entry = v.hash_windows.seal_once()
    assert entry is not None
    return entry


def read_chain(v):
    return state_io.read_json(v.config.CHAIN_FILE, default=[])


def write_chain(v, chain):
    state_io.write_json(v.config.CHAIN_FILE, chain)

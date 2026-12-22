"""
Unit tests for chain_client and blockchain/local_chain.py that need no
blockchain node: check_windows decisions (against an in-memory fake contract),
get_client failure reasons, revert decoding and log slicing.
"""
import json
import os
import sys

import pytest

BACKEND_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REPO_ROOT = os.path.dirname(BACKEND_DIR)
sys.path.insert(0, BACKEND_DIR)
sys.path.insert(0, os.path.join(REPO_ROOT, "blockchain"))

pytest.importorskip("web3", reason="pip install -r blockchain/requirements.txt")

import chain_client  # noqa: E402
import config  # noqa: E402
import local_chain  # noqa: E402
import vault_hash  # noqa: E402
from chain_client import MATCH, MISMATCH, MISSING_LOCALLY, NOT_ON_CHAIN  # noqa: E402


def fake_hash(i):
    return f"{i:02x}" * 32


class FakeChainClient(chain_client.ChainClient):
    """A ChainClient whose 'contract' is a list of batches in memory.
    check_windows only uses anchored_batches() and batch_window_hashes()."""

    def __init__(self, batches, events=True):
        self._batches = batches          # [(first_window_id, [hashes])]
        self._events = events

    def anchored_batches(self):
        return [{
            "batch_id": i, "first_window_id": first, "last_window_id": first + len(hashes) - 1,
            "merkle_root": chain_client.merkle_root(first, hashes), "anchored_at": 0,
            "anchored_by": "0x0", "last_window_hash": hashes[-1],
        } for i, (first, hashes) in enumerate(self._batches)]

    def batch_window_hashes(self):
        if self._events is True:
            return {i: list(hashes) for i, (_, hashes) in enumerate(self._batches)}
        if self._events is False:
            raise RuntimeError("logs pruned")
        return self._events


ANCHORED = [(0, [fake_hash(0), fake_hash(1), fake_hash(2)]), (3, [fake_hash(3), fake_hash(4)])]


def local_copy():
    return {w: fake_hash(w) for w in range(5)}


class TestCheckWindows:
    def test_everything_matches(self):
        result = FakeChainClient(ANCHORED).check_windows(local_copy())
        assert {w: r["state"] for w, r in result.items()} == {w: MATCH for w in range(5)}
        assert result[1] == {"state": MATCH, "batch_id": 0, "anchored_hash": fake_hash(1)}
        assert result[4]["batch_id"] == 1

    def test_only_the_changed_window_is_mismatch(self):
        local = local_copy()
        local[1] = "ee" * 32
        result = FakeChainClient(ANCHORED).check_windows(local)
        assert {w: r["state"] for w, r in result.items()} == {
            0: MATCH, 1: MISMATCH, 2: MATCH, 3: MATCH, 4: MATCH}
        assert result[1]["anchored_hash"] == fake_hash(1)

    def test_deleted_record_is_missing_locally(self):
        local = local_copy()
        del local[3]
        local[2] = None    # record exists but its logs are gone
        result = FakeChainClient(ANCHORED).check_windows(local)
        assert result[3] == {"state": MISSING_LOCALLY, "batch_id": 1, "anchored_hash": fake_hash(3)}
        assert result[2]["state"] == MISSING_LOCALLY
        assert result[4]["state"] == MATCH and result[0]["state"] == MATCH

    def test_windows_after_the_anchored_range_are_not_on_chain(self):
        local = local_copy()
        local[5] = fake_hash(5)
        local["6"] = fake_hash(6)      # string ids (JSON keys) are accepted
        result = FakeChainClient(ANCHORED).check_windows(local)
        assert result[5] == {"state": NOT_ON_CHAIN, "batch_id": None, "anchored_hash": None}
        assert result[6]["state"] == NOT_ON_CHAIN

    def test_empty_input_reports_every_anchored_window_missing(self):
        result = FakeChainClient(ANCHORED).check_windows({})
        assert sorted(result) == [0, 1, 2, 3, 4]
        assert all(r["state"] == MISSING_LOCALLY for r in result.values())

    def test_no_event_data_marks_the_whole_batch_mismatch(self):
        local = local_copy()
        local[4] = "ee" * 32
        result = FakeChainClient(ANCHORED, events=False).check_windows(local)
        assert result[3] == {"state": MISMATCH, "batch_id": 1, "anchored_hash": None}
        assert result[4]["state"] == MISMATCH
        assert result[0]["state"] == MATCH    # batch 0 root still matches

    def test_event_data_that_does_not_reproduce_the_root_is_ignored(self):
        forged = {0: [fake_hash(0), "ee" * 32, fake_hash(2)], 1: [fake_hash(3), fake_hash(4)]}
        local = local_copy()
        local[1] = "ee" * 32
        result = FakeChainClient(ANCHORED, events=forged).check_windows(local)
        assert result[1] == {"state": MISMATCH, "batch_id": 0, "anchored_hash": None}

    def test_hash_formats_are_normalised(self):
        local = {w: "0x" + h.upper() for w, h in local_copy().items()}
        result = FakeChainClient(ANCHORED).check_windows(local)
        assert all(r["state"] == MATCH for r in result.values())


@pytest.fixture
def data_dir(tmp_path, monkeypatch):
    """Point every config path at a temporary data folder."""
    monkeypatch.setattr(config, "DATA_DIR", str(tmp_path))
    monkeypatch.setattr(config, "DEPLOYMENT_FILE", str(tmp_path / "deployment.json"))
    monkeypatch.setattr(config, "CHAIN_FILE", str(tmp_path / "hash_chain.json"))
    monkeypatch.setattr(config, "LOG_FILE", str(tmp_path / "logs.txt"))
    return tmp_path


class TestGetClientReasons:
    def test_not_deployed(self, data_dir):
        client, reason = chain_client.get_client()
        assert client is None
        assert "python blockchain/deploy.py" in reason

    def test_invalid_deployment_file(self, data_dir):
        (data_dir / "deployment.json").write_text(json.dumps({"address": "not-an-address", "chain_id": 1}))
        client, reason = chain_client.get_client()
        assert client is None and "invalid" in reason

    def test_corrupt_deployment_file_does_not_raise(self, data_dir):
        (data_dir / "deployment.json").write_text("{oops")
        client, reason = chain_client.get_client()
        assert client is None and "Corrupt" in reason

    def test_unreachable_node(self, data_dir, monkeypatch):
        (data_dir / "deployment.json").write_text(json.dumps(
            {"address": "0x5fbdb2315678afecb367f032d93f642f64180aa3", "chain_id": 31337}))
        monkeypatch.setattr(config, "RPC_URL", "http://127.0.0.1:9")   # nothing listens on port 9
        client, reason = chain_client.get_client()
        assert client is None
        assert "Cannot reach" in reason and "127.0.0.1:9" in reason

    def test_without_web3(self, monkeypatch):
        monkeypatch.setattr(chain_client, "Web3", None)
        client, reason = chain_client.get_client()
        assert client is None and "web3 is not installed" in reason


def test_explain_revert_decodes_custom_errors():
    abi = [{"type": "error", "name": "NotContiguous",
            "inputs": [{"name": "a", "type": "uint64"}, {"name": "b", "type": "uint64"}]}]
    from eth_abi import encode
    from eth_utils import keccak
    data = "0x" + keccak(text="NotContiguous(uint64,uint64)")[:4].hex() + encode(["uint64", "uint64"], [3, 0]).hex()
    error = chain_client.ContractCustomError(data, data=data)
    assert chain_client.explain_revert(error, abi) == "NotContiguous(3, 0)"
    assert "boom" in chain_client.explain_revert(Exception("boom"), abi)


def test_send_transaction_needs_an_account():
    with pytest.raises(chain_client.ChainError, match="SENTINEL_ANCHOR_PRIVATE_KEY"):
        chain_client.send_transaction(None, None, None)


class TestLocalChain:
    """blockchain/local_chain.py: slicing logs.txt into windows and hashing them."""

    def seal(self, data_dir, sizes):
        lines_all, entries, prev = [], [], vault_hash.GENESIS_HASH
        for w, n in enumerate(sizes):
            lines = [f"window {w} line {i}  with  spaces" for i in range(n)]
            h = vault_hash.window_hash(prev, lines)
            entries.append({"window_id": w, "num_lines": n, "previous_hash": prev,
                            "window_hash": h, "hash_version": 2})
            lines_all += lines
            prev = h
        (data_dir / "logs.txt").write_text("\n".join(lines_all) + "\n", encoding="utf-8")
        (data_dir / "hash_chain.json").write_text(json.dumps(entries), encoding="utf-8")
        return entries

    def test_recompute_matches_seals(self, data_dir):
        entries = self.seal(data_dir, [2, 3, 1])
        loaded = local_chain.load_entries()
        assert local_chain.recompute_hashes(loaded, local_chain.read_log_lines()) == \
            local_chain.sealed_hashes(entries)

    def test_edited_line_changes_only_its_window(self, data_dir):
        entries = self.seal(data_dir, [2, 3, 1])
        lines = local_chain.read_log_lines()
        lines[3] = "window 1 line 1  EDITED\n"
        recomputed = local_chain.recompute_hashes(entries, lines)
        sealed = local_chain.sealed_hashes(entries)
        assert [w for w in sealed if recomputed[w] != sealed[w]] == [1]

    def test_deleted_record_does_not_shift_later_windows(self, data_dir):
        entries = self.seal(data_dir, [2, 3, 1, 2])
        del entries[1]
        recomputed = local_chain.recompute_hashes(entries, local_chain.read_log_lines())
        assert recomputed == local_chain.sealed_hashes(entries)

    def test_truncated_logs_give_none(self, data_dir):
        entries = self.seal(data_dir, [2, 3])
        recomputed = local_chain.recompute_hashes(entries, local_chain.read_log_lines()[:3])
        assert recomputed[0] is not None and recomputed[1] is None

    def test_legacy_v1_entries_use_v1_hashing(self, data_dir):
        lines = ["a b", "c"]
        entry = {"window_id": 0, "num_lines": 2, "previous_hash": vault_hash.GENESIS_HASH,
                 "window_hash": vault_hash.window_hash(vault_hash.GENESIS_HASH, lines, version=1)}
        recomputed = local_chain.recompute_hashes([entry], [l + "\n" for l in lines])
        assert recomputed[0] == entry["window_hash"]

    def test_missing_files_mean_empty(self, data_dir):
        assert local_chain.load_entries() == []
        assert local_chain.read_log_lines() == []

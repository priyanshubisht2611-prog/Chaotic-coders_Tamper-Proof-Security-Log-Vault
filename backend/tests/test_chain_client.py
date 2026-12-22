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


# ---------------------------------------------------------------------------
# Review fixes: corrupted seals, line insert/delete, lock contention,
# RPC URL redaction, malformed signing key, --anchorer validation.
# ---------------------------------------------------------------------------

class TestCorruptedHashes:
    """A corrupted seal is tampering to REPORT, not a reason to crash."""

    @pytest.mark.parametrize("bad", ["zz" + "00" * 31, "ab" * 31, "0x12", "not a hash", 12345])
    def test_unparsable_hash_is_mismatch_not_an_exception(self, bad):
        local = local_copy()
        local[1] = bad
        result = FakeChainClient(ANCHORED).check_windows(local)
        assert states(result) == {0: MATCH, 1: MISMATCH, 2: MATCH, 3: MATCH, 4: MATCH}
        assert result[1]["anchored_hash"] == fake_hash(1)

    def test_unparsable_hash_without_event_data_marks_its_batch(self):
        local = local_copy()
        local[3] = "zz" * 32
        result = FakeChainClient(ANCHORED, events=False).check_windows(local)
        assert result[3]["state"] == MISMATCH and result[4]["state"] == MISMATCH
        assert result[0]["state"] == MATCH

    def test_unparsable_hash_beyond_the_anchors_is_not_on_chain(self):
        local = local_copy()
        local[5] = "zz" * 32
        assert FakeChainClient(ANCHORED).check_windows(local)[5]["state"] == NOT_ON_CHAIN

    def test_parse_hash(self):
        assert chain_client.parse_hash("0x" + "AB" * 32) == "ab" * 32
        for bad in ["zz" * 32, "ab" * 31, None, 7]:
            with pytest.raises(ValueError):
                chain_client.parse_hash(bad)


def states(result):
    return {w: r["state"] for w, r in sorted(result.items())}


class TestLineInsertDeleteResync:
    """Deleting or inserting a log line must flag only the window it happened in."""

    def seal(self, sizes):
        lines_all, entries, prev = [], [], vault_hash.GENESIS_HASH
        for w, n in enumerate(sizes):
            lines = [f"w{w} event {i}\n" for i in range(n)]
            h = vault_hash.window_hash(prev, lines)
            entries.append({"window_id": w, "num_lines": n, "previous_hash": prev,
                            "window_hash": h, "hash_version": 2})
            lines_all += lines
            prev = h
        return entries, lines_all

    def changed(self, entries, lines):
        recomputed = local_chain.recompute_hashes(entries, lines)
        sealed = local_chain.sealed_hashes(entries)
        return [w for w in sealed if recomputed[w] != sealed[w]]

    def test_deleted_line_flags_only_its_window(self):
        entries, lines = self.seal([3] * 6)
        del lines[4]                        # second line of window 1
        assert self.changed(entries, lines) == [1]

    def test_inserted_line_flags_only_its_window(self):
        entries, lines = self.seal([3] * 6)
        lines.insert(4, "injected line\n")
        assert self.changed(entries, lines) == [1]

    def test_deleted_line_in_the_last_window(self):
        entries, lines = self.seal([2, 3, 2])
        del lines[-1]
        recomputed = local_chain.recompute_hashes(entries, lines)
        assert self.changed(entries, lines) == [2] and recomputed[2] is None

    def test_deleted_lines_in_two_windows(self):
        entries, lines = self.seal([3, 3, 3, 3, 3])
        del lines[10]                        # window 3
        del lines[1]                         # window 0
        assert self.changed(entries, lines) == [0, 3]

    def test_deleted_record_and_deleted_line_together(self):
        entries, lines = self.seal([3, 3, 3, 3])
        del lines[10]                        # window 3
        del entries[1]                       # record of window 1
        assert self.changed(entries, lines) == [3]

    def test_verify_onchain_reports_only_the_touched_window(self):
        import verify_onchain
        entries, lines = self.seal([3] * 6)
        client = FakeChainClient([(0, [e["window_hash"] for e in entries])])
        del lines[4]
        rows = verify_onchain.verify(client, entries, lines)
        assert [(w, s) for w, s, _ in rows] == [(0, MATCH), (1, MISMATCH)] + [(w, MATCH) for w in range(2, 6)]

    def test_verify_onchain_reports_a_corrupted_seal(self):
        import verify_onchain
        entries, lines = self.seal([3] * 4)
        client = FakeChainClient([(0, [e["window_hash"] for e in entries])])
        entries[2] = dict(entries[2], window_hash="zz" + entries[2]["window_hash"][2:])
        rows = {w: (s, d) for w, s, d in verify_onchain.verify(client, entries, lines)}
        assert rows[2][0] == MISMATCH and "sealed hash rewritten" in rows[2][1]
        assert [rows[w][0] for w in (0, 1, 3)] == [MATCH] * 3


class TestAnchoringLock:
    def test_held_lock_becomes_a_chain_error(self, data_dir, monkeypatch):
        import state_io
        monkeypatch.setattr(chain_client, "ANCHOR_LOCK_TIMEOUT_SECONDS", 0.2)
        client = FakeChainClient(ANCHORED)
        with state_io.locked(config.DEPLOYMENT_FILE):
            with pytest.raises(chain_client.ChainError, match="Another anchoring run is in progress"):
                client.anchor_pending([])

    def test_lock_is_released_after_a_refusal(self, data_dir):
        import state_io
        client = FakeChainClient(ANCHORED)
        client.next_window_id = lambda: 5
        conflicting = [{"window_id": 1, "window_hash": "ee" * 32}]
        with pytest.raises(chain_client.ChainError, match="differ from their on-chain anchor"):
            client.anchor_pending(conflicting)
        with state_io.locked(config.DEPLOYMENT_FILE, timeout=0.2):
            pass                             # would raise TimeoutError if still held

    def test_malformed_pending_hash_is_refused(self, data_dir):
        client = FakeChainClient(ANCHORED)
        client.next_window_id = lambda: 5
        client.contract = None
        pending = [{"window_id": 5, "window_hash": "zz" * 32, "previous_hash": fake_hash(4)}]
        client._check_pending_links = lambda pending, next_id: None
        with pytest.raises(chain_client.ChainError, match="malformed window_hash"):
            client.anchor_pending([{"window_id": w, "window_hash": fake_hash(w)} for w in range(5)] + pending)


class TestRpcUrlRedaction:
    @pytest.mark.parametrize("url, shown", [
        ("https://eth-sepolia.example.com/v2/SECRETKEY", "https://eth-sepolia.example.com"),
        ("https://user:pass@rpc.example.com:8443/path?apikey=SECRETKEY", "https://rpc.example.com:8443"),
        ("http://127.0.0.1:8545", "http://127.0.0.1:8545"),
        ("http://[::1]:8545/x", "http://[::1]:8545"),
        ("not a url", "<RPC URL>"),
    ])
    def test_redact_url(self, url, shown):
        assert chain_client.redact_url(url) == shown

    def test_get_client_reason_never_contains_the_path_or_query(self, data_dir, monkeypatch):
        (data_dir / "deployment.json").write_text(json.dumps(
            {"address": "0x5fbdb2315678afecb367f032d93f642f64180aa3", "chain_id": 31337}))
        monkeypatch.setattr(config, "RPC_URL", "http://user:pw@127.0.0.1:9/v2/MY-PROVIDER-API-KEY?k=SECRET")
        client, reason = chain_client.get_client()
        assert client is None and "Cannot reach" in reason
        for secret in ("MY-PROVIDER-API-KEY", "SECRET", "/v2", "user", "pw@"):
            assert secret not in reason
        assert "http://127.0.0.1:9" in reason

    def test_safe_message_scrubs_the_url_from_library_errors(self, monkeypatch):
        monkeypatch.setattr(config, "RPC_URL", "https://rpc.example.com/v2/KEY123")
        error = Exception("404 Client Error: Not Found for url: https://rpc.example.com/v2/KEY123")
        assert "KEY123" not in chain_client.safe_message(error)

    def test_safe_message_scrubs_a_path_only_quote_and_user_info(self, monkeypatch):
        monkeypatch.setattr(config, "RPC_URL", "https://bob:pw123@rpc.example.com/v2/KEY123?apikey=Q9")
        error = Exception("HTTPSConnectionPool(host='rpc.example.com'): Max retries exceeded "
                          "with url: /v2/KEY123?apikey=Q9 (user bob, password pw123)")
        shown = chain_client.safe_message(error)
        for secret in ("KEY123", "Q9", "bob", "pw123"):
            assert secret not in shown

    def test_public_status_never_shows_the_rpc_url_of_a_failed_check(self, client, monkeypatch):
        """Regression: a 429 from a hosted provider quoted the full RPC URL (with
        its API key) in chain.reason of the unauthenticated /api/status route."""
        import requests
        url = "http://127.0.0.1:9/v2/SECRETPROVIDERKEY123"
        monkeypatch.setattr(config, "RPC_URL", url)

        class RateLimited:
            chain_id, address = 31337, "0x" + "1" * 40

            def check_windows(self, hashes):
                raise requests.HTTPError(f"429 Client Error: Too Many Requests for url: {url}")

        monkeypatch.setattr(chain_client, "get_client", lambda: (RateLimited(), None))
        body = client.get("/api/status").get_data(as_text=True)
        assert "Blockchain check failed: 429 Client Error" in body
        assert "SECRETPROVIDERKEY123" not in body and "/v2/" not in body


class TestMalformedSigningKey:
    BAD_KEY = "0xnothex-but-secretish"

    def test_signing_account_raises_a_clear_error_without_the_key(self, monkeypatch):
        monkeypatch.setattr(config, "ANCHOR_PRIVATE_KEY", self.BAD_KEY)
        with pytest.raises(chain_client.ChainError) as info:
            chain_client.signing_account(None)
        assert "SENTINEL_ANCHOR_PRIVATE_KEY is not a valid private key" in str(info.value)
        assert self.BAD_KEY not in str(info.value) and "secretish" not in str(info.value)
        assert info.value.__cause__ is None and info.value.__suppress_context__

    def test_read_only_client_explains_why_it_cannot_anchor(self, data_dir):
        client = FakeChainClient(ANCHORED)
        client.account, client.signer_error = None, "SENTINEL_ANCHOR_PRIVATE_KEY is not a valid private key"
        client.next_window_id = lambda: 5
        client._check_pending_links = lambda pending, next_id: None
        entries = [{"window_id": w, "window_hash": fake_hash(w)} for w in range(6)]
        with pytest.raises(chain_client.ChainError, match="Cannot anchor: SENTINEL_ANCHOR_PRIVATE_KEY"):
            client.anchor_pending(entries)
        # Reading still works.
        assert states(client.check_windows(local_copy())) == {w: MATCH for w in range(5)}


class TestDeployAnchorerValidation:
    def test_invalid_anchorer_is_rejected_before_anything_is_deployed(self, data_dir, monkeypatch):
        import deploy
        monkeypatch.setattr(config, "RPC_URL", "http://127.0.0.1:9")   # would fail if reached
        monkeypatch.setattr(deploy, "ensure_artifact",
                            lambda: pytest.fail("must validate --anchorer before compiling/deploying"))
        with pytest.raises(chain_client.ChainError, match="not a valid Ethereum address"):
            deploy.deploy(anchorer="0x1234")
        assert deploy.main(["--anchorer", "0x1234"]) == 1
        assert not (data_dir / "deployment.json").exists()

    def test_checked_address_checksums(self):
        import deploy
        lower = "0x5fbdb2315678afecb367f032d93f642f64180aa3"
        assert deploy.checked_address(lower) == "0x5FbDB2315678afecb367f032d93F642f64180aa3"

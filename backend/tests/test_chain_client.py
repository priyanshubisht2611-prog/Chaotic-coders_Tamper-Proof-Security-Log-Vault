"""
Unit tests for chain_client that need no blockchain node: check_windows
decisions (against an in-memory fake contract), get_client failure reasons,
revert decoding and RPC URL redaction.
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

    def test_deployment_file_must_match_the_pinned_contract(self, data_dir, monkeypatch):
        """Review finding: deployment.json is in the data folder, so an attacker
        could point it at a contract of their own; the pin outside wins."""
        (data_dir / "deployment.json").write_text(json.dumps(
            {"address": "0x8464135c8f25da09e49bc8782676a84730c318bc", "chain_id": 31337}))
        monkeypatch.setattr(config, "CONTRACT_ADDRESS", "0x5fbdb2315678afecb367f032d93f642f64180aa3")
        monkeypatch.setattr(config, "RPC_URL", "http://127.0.0.1:9")   # refused before any network call
        client, reason = chain_client.get_client()
        assert client is None and "SENTINEL_CONTRACT_ADDRESS pins" in reason

    def test_invalid_pin(self, data_dir, monkeypatch):
        monkeypatch.setattr(config, "CONTRACT_ADDRESS", "0x1234")
        client, reason = chain_client.get_client()
        assert client is None and "SENTINEL_CONTRACT_ADDRESS is not a valid address" in reason

    def test_contract_expected(self, data_dir, monkeypatch):
        assert chain_client.contract_expected() is False
        monkeypatch.setattr(config, "CONTRACT_ADDRESS", "0x5fbdb2315678afecb367f032d93f642f64180aa3")
        assert chain_client.contract_expected() is True
        monkeypatch.setattr(config, "CONTRACT_ADDRESS", None)
        (data_dir / "deployment.json").write_text("{}")
        assert chain_client.contract_expected() is True

    def test_deploy_never_replaces_a_pinned_contract(self, data_dir, monkeypatch):
        import deploy
        monkeypatch.setattr(config, "CONTRACT_ADDRESS", "0x5fbdb2315678afecb367f032d93f642f64180aa3")
        monkeypatch.setattr(config, "RPC_URL", "http://127.0.0.1:9")   # would fail if reached
        with pytest.raises(chain_client.ChainError, match="SENTINEL_CONTRACT_ADDRESS pins"):
            deploy.deploy(force=True)
        assert not (data_dir / "deployment.json").exists()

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


# ---------------------------------------------------------------------------
# Review fixes: corrupted seals, lock contention,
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

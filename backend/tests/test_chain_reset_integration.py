"""
reset_demo (live_demo.archive_and_reset) followed by anchoring, end to end on a
real local chain. Skipped unless a node is listening on config.RPC_URL and the
contract is compiled (see test_chain_integration.py for how to start one).

Regression: after a reset the first new window started from the genesis hash,
so anchor_pending refused it ("does not link to the previous window hash") and
every new window stayed PENDING_ANCHOR forever.
"""
import os
import sys

import pytest

from test_core_support import read_chain, seal, vault  # noqa: F401  (sets sys.path)

pytest.importorskip("web3", reason="pip install -r blockchain/requirements.txt")

import chain_client  # noqa: E402
import config  # noqa: E402
import state_io  # noqa: E402
from web3 import Web3  # noqa: E402

BLOCKCHAIN_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
                              "blockchain")
if BLOCKCHAIN_DIR not in sys.path:
    sys.path.insert(0, BLOCKCHAIN_DIR)

import anchor_to_chain  # noqa: E402  (blockchain/anchor_to_chain.py)
import deploy  # noqa: E402  (blockchain/deploy.py)

REAL_GET_CLIENT = chain_client.get_client     # the vault fixture replaces it with "offline"


def _node_available():
    try:
        w3 = Web3(Web3.HTTPProvider(config.RPC_URL, request_kwargs={"timeout": 2}))
        return w3.is_connected() and w3.eth.chain_id in chain_client.LOCAL_DEV_CHAIN_IDS
    except Exception:
        return False


pytestmark = [
    pytest.mark.skipif(not _node_available(),
                       reason=f"no local dev chain at {config.RPC_URL} (run: cd blockchain && npx hardhat node)"),
    pytest.mark.skipif(not os.path.exists(config.CONTRACT_ARTIFACT),
                       reason="contract not compiled (run: cd blockchain && npx hardhat compile)"),
]


def go_online(v, monkeypatch):
    """Deploy a fresh LogVault for this vault and use the real chain client."""
    monkeypatch.setattr(config, "ANCHOR_PRIVATE_KEY", None)
    deploy.deploy()
    monkeypatch.setattr(chain_client, "get_client", REAL_GET_CLIENT)
    client, reason = chain_client.get_client()
    assert client is not None, reason
    return client


def report(v):
    r = v.verification_core.get_report()
    return [(w["window_id"], w["status"]) for w in r["windows"]], r


def test_after_reset_new_windows_are_anchored_as_the_next_batch(vault, monkeypatch):
    client = go_online(vault, monkeypatch)
    seal(vault, "run1 w0 a", "run1 w0 b")
    seal(vault, "run1 w1 a")
    assert vault.hash_windows.anchor_new_windows() == "anchored windows [0, 1] in batch 0"
    assert report(vault)[0] == [(0, "INTACT"), (1, "INTACT")]

    vault.live_demo.archive_and_reset()
    anchored_last = client.anchored_batches()[-1]["last_window_hash"]
    runs = state_io.read_json(vault.hash_windows.ARCHIVED_RUNS_FILE)
    assert runs[0]["last_window_hash"] == anchored_last

    first = seal(vault, "run2 w2 a", "run2 w2 b")
    seal(vault, "run2 w3 a")
    assert first["window_id"] == 2 and first["previous_hash"] == anchored_last
    assert report(vault)[0] == [(2, "PENDING_ANCHOR"), (3, "PENDING_ANCHOR")]

    assert vault.hash_windows.anchor_new_windows() == "anchored windows [2, 3] in batch 1"
    assert [(b["first_window_id"], b["last_window_id"]) for b in client.anchored_batches()] == [(0, 1), (2, 3)]
    statuses, full = report(vault)
    assert statuses == [(2, "INTACT"), (3, "INTACT")]     # archived 0 and 1 re-verified, still INTACT
    assert full["chain"]["connected"] is True and full["chain"]["reason"] is None
    assert vault.verify.main() == 0


def test_after_reset_of_a_never_anchored_run_both_runs_are_anchored(vault, monkeypatch, capsys):
    seal(vault, "run1 w0")                               # chain offline: sealed, not anchored
    seal(vault, "run1 w1 a", "run1 w1 b")
    archived_last = read_chain(vault)[-1]["window_hash"]
    vault.live_demo.archive_and_reset()
    first = seal(vault, "run2 w2")
    seal(vault, "run2 w3")
    assert first["window_id"] == 2 and first["previous_hash"] == archived_last

    client = go_online(vault, monkeypatch)
    assert report(vault)[0] == [(2, "PENDING_ANCHOR"), (3, "PENDING_ANCHOR")]
    capsys.readouterr()
    assert anchor_to_chain.main() == 0                   # the CLI anchors the archived windows first
    assert "Anchored windows 0..3 (4 window(s)) as batch 0" in capsys.readouterr().out
    assert [(b["first_window_id"], b["last_window_id"]) for b in client.anchored_batches()] == [(0, 3)]
    statuses, full = report(vault)
    assert statuses == [(2, "INTACT"), (3, "INTACT")]
    assert full["chain"]["reason"] is None

    # The next run continues from the anchored tip again.
    vault.live_demo.archive_and_reset()
    seal(vault, "run3 w4")
    assert vault.hash_windows.anchor_new_windows() == "anchored windows [4] in batch 1"
    assert report(vault)[0] == [(4, "INTACT")]


def test_deleting_the_newest_anchored_record_does_not_block_anchoring(vault, monkeypatch):
    """Regression: the next seal reused id 2, sealed its lines again, showed
    TAMPERED and every later anchoring attempt was refused."""
    go_online(vault, monkeypatch)
    for w in range(3):
        seal(vault, f"w{w} a", f"w{w} b")
    assert vault.hash_windows.anchor_new_windows() == "anchored windows [0, 1, 2] in batch 0"
    vault.live_demo.attack_delete_window(2)
    assert seal(vault, "w3 a")["window_id"] == 3
    assert vault.hash_windows.anchor_new_windows() == "anchored windows [3] in batch 1"
    assert report(vault)[0] == [(0, "INTACT"), (1, "INTACT"), (2, "MISSING"), (3, "INTACT")]

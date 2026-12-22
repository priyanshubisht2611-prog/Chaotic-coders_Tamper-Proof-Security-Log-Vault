"""
Integration tests against a real local chain. Skipped unless a node is
listening on config.RPC_URL and the contract is compiled:

    cd blockchain && npm ci && npx hardhat compile
    npx hardhat node                                  # in another terminal
    python -m pytest backend/tests/test_chain_integration.py

Every test deploys its own fresh LogVault, so they do not interfere.
"""
import json
import os
import subprocess
import sys

import pytest

BACKEND_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REPO_ROOT = os.path.dirname(BACKEND_DIR)
BLOCKCHAIN_DIR = os.path.join(REPO_ROOT, "blockchain")
sys.path.insert(0, BACKEND_DIR)
sys.path.insert(0, BLOCKCHAIN_DIR)

pytest.importorskip("web3", reason="pip install -r blockchain/requirements.txt")

import chain_client  # noqa: E402
import config  # noqa: E402
import deploy  # noqa: E402  (blockchain/deploy.py)
import state_io  # noqa: E402
import vault_hash  # noqa: E402
from chain_client import MATCH, MISMATCH, MISSING_LOCALLY, NOT_ON_CHAIN, ChainError  # noqa: E402
from eth_account import Account  # noqa: E402
from web3 import Web3  # noqa: E402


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


@pytest.fixture
def data_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA_DIR", str(tmp_path))
    monkeypatch.setattr(config, "DEPLOYMENT_FILE", str(tmp_path / "deployment.json"))
    monkeypatch.setattr(config, "CHAIN_FILE", str(tmp_path / "hash_chain.json"))
    monkeypatch.setattr(config, "LOG_FILE", str(tmp_path / "logs.txt"))
    monkeypatch.setattr(config, "ANCHOR_PRIVATE_KEY", None)
    return tmp_path


@pytest.fixture
def client(data_dir):
    deploy.deploy()
    c, reason = chain_client.get_client()
    assert c is not None, reason
    return c


def make_chain(count, start=0, prev=vault_hash.GENESIS_HASH, tag="x"):
    """Sealed hash_chain.json entries plus their log lines."""
    entries, lines_all = [], []
    for w in range(start, start + count):
        lines = [f"{tag} window {w} event {i}" for i in range(2 + w % 3)]
        h = vault_hash.window_hash(prev, lines)
        entries.append({"window_id": w, "num_lines": len(lines), "previous_hash": prev,
                        "window_hash": h, "hash_version": 2})
        lines_all += lines
        prev = h
    return entries, lines_all


def states(result):
    return {w: r["state"] for w, r in sorted(result.items())}


def test_python_merkle_root_and_proofs_agree_with_the_contract(client):
    fn = client.contract.functions
    for first, n in [(0, 1), (0, 2), (4, 3), (10, 5), (0, 8), (7, 13)]:
        hashes = [vault_hash.window_hash(vault_hash.GENESIS_HASH, [f"{first}-{i}"]) for i in range(n)]
        on_chain = fn.computeRoot(first, [vault_hash.to_bytes32(h) for h in hashes]).call()
        assert vault_hash.from_bytes32(on_chain) == chain_client.merkle_root(first, hashes)
        assert vault_hash.from_bytes32(fn.leafHash(first, vault_hash.to_bytes32(hashes[0])).call()) == \
            chain_client.leaf_hash(first, hashes[0]).hex()

    entries, _ = make_chain(5)
    client.anchor_pending(entries)
    hashes = [e["window_hash"] for e in entries]
    for i, h in enumerate(hashes):
        proof = chain_client.merkle_proof(0, hashes, i)
        assert fn.verifyWindow(i, vault_hash.to_bytes32(h), proof).call() is True
    assert fn.verifyWindow(1, vault_hash.to_bytes32(hashes[2]), chain_client.merkle_proof(0, hashes, 2)).call() is False


def test_anchor_and_check_windows_end_to_end(client):
    entries, _ = make_chain(4)
    result = client.anchor_pending(entries)
    assert result["anchored"] == [0, 1, 2, 3] and result["batch_id"] == 0
    assert result["tx_hash"].startswith("0x")
    assert client.anchor_pending(entries) == {"anchored": [], "batch_id": None, "tx_hash": None}

    more, _ = make_chain(2, start=4, prev=entries[-1]["window_hash"])
    entries += more
    assert client.anchor_pending(entries)["anchored"] == [4, 5]

    batches = client.anchored_batches()
    assert [(b["batch_id"], b["first_window_id"], b["last_window_id"]) for b in batches] == [(0, 0, 3), (1, 4, 5)]
    assert batches[1]["last_window_hash"] == entries[5]["window_hash"]
    assert batches[0]["anchored_by"] == client.account
    assert batches[0]["anchored_at"] > 0

    hashes = {e["window_id"]: e["window_hash"] for e in entries}
    assert set(states(client.check_windows(hashes)).values()) == {MATCH}

    changed = dict(hashes)
    changed[2] = "ab" * 32
    del changed[5]
    changed[6] = "cd" * 32
    result = client.check_windows(changed)
    assert states(result) == {0: MATCH, 1: MATCH, 2: MISMATCH, 3: MATCH, 4: MATCH,
                              5: MISSING_LOCALLY, 6: NOT_ON_CHAIN}
    assert result[2]["anchored_hash"] == hashes[2] and result[2]["batch_id"] == 0
    assert result[5]["anchored_hash"] == hashes[5] and result[5]["batch_id"] == 1


def test_anchor_pending_refuses_conflicting_local_chains(client):
    entries, _ = make_chain(3)
    client.anchor_pending(entries)

    rewritten = [dict(e) for e in entries]
    rewritten[1]["window_hash"] = "ee" * 32
    with pytest.raises(ChainError, match=r"window\(s\) \[1\]"):
        client.anchor_pending(rewritten)

    # A chain that was reset and re-sealed from window 0 with other content.
    reset, _ = make_chain(4, tag="after-reset")
    with pytest.raises(ChainError, match="differ from their on-chain anchor"):
        client.anchor_pending(reset)

    # A pending window that does not link to the last anchored hash (forked chain).
    fork, _ = make_chain(1, start=3, prev="12" * 32)
    with pytest.raises(ChainError, match="does not link"):
        client.anchor_pending(entries + fork)

    # A gap: window 3 is missing locally, 4 is pending.
    gap, _ = make_chain(1, start=4, prev=entries[-1]["window_hash"])
    with pytest.raises(ChainError, match="expects window 3"):
        client.anchor_pending(entries + gap)

    assert client.next_window_id() == 3   # nothing was anchored by the refused calls


def test_only_anchorers_can_anchor_and_private_key_signing_works(client, monkeypatch):
    # Throwaway key generated for this test only, funded from the dev node's account.
    key = Account.create()
    w3, owner = client.w3, client.account
    w3.eth.wait_for_transaction_receipt(
        w3.eth.send_transaction({"from": owner, "to": key.address, "value": w3.to_wei(1, "ether")}))
    monkeypatch.setattr(config, "ANCHOR_PRIVATE_KEY", key.key.hex())

    signer_client, reason = chain_client.get_client()
    assert signer_client is not None, reason
    assert signer_client.account.address == key.address

    entries, _ = make_chain(2)
    with pytest.raises(ChainError, match=r"NotAnchorer\(0x"):
        signer_client.anchor_pending(entries)

    chain_client.send_transaction(w3, owner, client.contract.functions.addAnchorer(key.address))
    result = signer_client.anchor_pending(entries)
    assert result["anchored"] == [0, 1]
    assert client.anchored_batches()[0]["anchored_by"] == key.address


def test_get_client_rejects_wrong_chain_missing_code_and_old_contracts(client, data_dir):
    good = state_io.read_json(config.DEPLOYMENT_FILE)

    state_io.write_json(config.DEPLOYMENT_FILE, dict(good, chain_id=1))
    c, reason = chain_client.get_client()
    assert c is None and "deployed on chain 1" in reason

    # A lowercase (non-checksum) address is fine; an address without code is not.
    state_io.write_json(config.DEPLOYMENT_FILE, dict(good, address=good["address"].lower()))
    assert chain_client.get_client()[0] is not None
    state_io.write_json(config.DEPLOYMENT_FILE, dict(good, address="0x" + "42" * 20))
    c, reason = chain_client.get_client()
    assert c is None and "No contract code" in reason and "redeploy" in reason

    # Code that is not LogVault v2: a 1-byte contract (STOP) that answers every call with nothing.
    w3, owner = client.w3, client.account
    receipt = w3.eth.wait_for_transaction_receipt(w3.eth.send_transaction(
        {"from": owner, "data": "0x6001600c60003960016000f300"}))
    state_io.write_json(config.DEPLOYMENT_FILE, dict(good, address=receipt["contractAddress"]))
    c, reason = chain_client.get_client()
    assert c is None and "not a LogVault v2 contract" in reason


def test_pinned_contract_survives_a_deleted_or_repointed_deployment_file(client, data_dir, monkeypatch):
    """Review finding: deleting deployment.json made the vault look 'not deployed'
    (deleted windows went unreported), and pointing it at a contract the
    attacker deployed made rewritten logs verify. SENTINEL_CONTRACT_ADDRESS,
    kept outside the data folder, stops both."""
    entries, _ = make_chain(2)
    client.anchor_pending(entries)
    monkeypatch.setattr(config, "CONTRACT_ADDRESS", client.address)

    os.remove(config.DEPLOYMENT_FILE)
    pinned, reason = chain_client.get_client()
    assert pinned is not None and pinned.address == client.address, reason
    assert states(pinned.check_windows({})) == {0: MISSING_LOCALLY, 1: MISSING_LOCALLY}

    # The attacker's own contract, deployed from another account of the node.
    w3 = client.w3
    artifact = chain_client.load_artifact()
    factory = w3.eth.contract(abi=artifact["abi"], bytecode=artifact["bytecode"])
    receipt = chain_client.send_transaction(w3, w3.eth.accounts[1], factory.constructor())
    state_io.write_json(config.DEPLOYMENT_FILE, {"address": receipt["contractAddress"], "chain_id": 31337})
    repointed, reason = chain_client.get_client()
    assert repointed is None and "SENTINEL_CONTRACT_ADDRESS pins" in reason


def test_deploy_refuses_to_orphan_existing_anchors(client):
    client.anchor_pending(make_chain(1)[0])
    with pytest.raises(ChainError, match="--force"):
        deploy.deploy()
    record = deploy.deploy(force=True)
    assert record["address"] != client.address


def run_script(name, cwd, data_dir):
    env = dict(os.environ, SENTINEL_DATA_DIR=str(data_dir), PYTHONIOENCODING="utf-8")
    env.pop("SENTINEL_ANCHOR_PRIVATE_KEY", None)
    return subprocess.run([sys.executable, os.path.join(BLOCKCHAIN_DIR, name)], cwd=cwd, env=env,
                          capture_output=True, text=True, timeout=120)


def test_scripts_work_from_any_directory(data_dir, tmp_path_factory):
    entries, lines = make_chain(5)
    state_io.write_json(str(data_dir / "hash_chain.json"), entries)
    (data_dir / "logs.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
    elsewhere = tmp_path_factory.mktemp("some-other-cwd")

    deployed = run_script("deploy.py", elsewhere, data_dir)
    assert deployed.returncode == 0, deployed.stdout + deployed.stderr
    assert json.loads((data_dir / "deployment.json").read_text())["chain_id"] == 31337

    anchored = run_script("anchor_to_chain.py", REPO_ROOT, data_dir)
    assert anchored.returncode == 0, anchored.stdout + anchored.stderr
    assert "Anchored windows 0..4" in anchored.stdout

    verified = run_script("verify_onchain.py", BLOCKCHAIN_DIR, data_dir)
    assert verified.returncode == 0, verified.stdout + verified.stderr
    assert "Total 5: 5 intact" in verified.stdout

    # Edit one log line of window 2 -> exactly that window is reported.
    logs = (data_dir / "logs.txt").read_text(encoding="utf-8").splitlines()
    first_line_of_2 = entries[0]["num_lines"] + entries[1]["num_lines"]
    logs[first_line_of_2] += " (edited)"
    (data_dir / "logs.txt").write_text("\n".join(logs) + "\n", encoding="utf-8")
    verified = run_script("verify_onchain.py", elsewhere, data_dir)
    assert verified.returncode == 1
    assert "4 intact, 0 pending anchor, 1 tampered" in verified.stdout
    assert "     2  TAMPERED" in verified.stdout

    # Anchoring refuses while a pending window's logs do not match its seal.
    more, more_lines = make_chain(1, start=5, prev=entries[-1]["window_hash"])
    state_io.write_json(str(data_dir / "hash_chain.json"), entries + more)
    with open(data_dir / "logs.txt", "a", encoding="utf-8") as f:
        f.write("tampered " + more_lines[0] + "\n" + "\n".join(more_lines[1:]) + "\n")
    refused = run_script("anchor_to_chain.py", elsewhere, data_dir)
    assert refused.returncode == 1 and "REFUSED" in refused.stdout


def test_malformed_key_gives_a_read_only_client(client, monkeypatch):
    entries, _ = make_chain(2)
    client.anchor_pending(entries)
    monkeypatch.setattr(config, "ANCHOR_PRIVATE_KEY", "0xnothex")
    reader, reason = chain_client.get_client()
    assert reader is not None, reason          # verification keeps working
    assert reader.account is None and "not a valid private key" in reader.signer_error
    assert set(states(reader.check_windows({e["window_id"]: e["window_hash"] for e in entries})).values()) == {MATCH}
    more, _ = make_chain(1, start=2, prev=entries[-1]["window_hash"])
    with pytest.raises(ChainError, match="Cannot anchor: SENTINEL_ANCHOR_PRIVATE_KEY"):
        reader.anchor_pending(entries + more)


def test_deploy_with_anchorer_saves_the_deployment_and_allows_it(data_dir):
    extra = Account.create().address
    record = deploy.deploy(anchorer=extra.lower())
    assert state_io.read_json(config.DEPLOYMENT_FILE)["address"] == record["address"]
    c, reason = chain_client.get_client()
    assert c is not None, reason
    assert c.contract.functions.isAnchorer(extra).call() is True


def test_verify_script_flags_a_deleted_or_inserted_line_from_its_window_on(data_dir):
    """Windows sit at fixed positions: the window with the deleted or inserted
    line and every window after it (their lines moved) are TAMPERED; the windows
    before it stay INTACT. Same result as /api/status and backend/verify.py."""
    entries, lines = make_chain(6)
    state_io.write_json(str(data_dir / "hash_chain.json"), entries)
    (data_dir / "logs.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
    assert run_script("deploy.py", REPO_ROOT, data_dir).returncode == 0
    assert run_script("anchor_to_chain.py", REPO_ROOT, data_dir).returncode == 0

    second_line_of_1 = entries[0]["num_lines"] + 1
    for change in ("delete", "insert"):
        changed = list(lines)
        if change == "delete":
            del changed[second_line_of_1]
        else:
            changed.insert(second_line_of_1, "injected line")
        (data_dir / "logs.txt").write_text("\n".join(changed) + "\n", encoding="utf-8")
        verified = run_script("verify_onchain.py", REPO_ROOT, data_dir)
        assert verified.returncode == 1, verified.stdout + verified.stderr
        assert "Total 6: 1 intact, 0 pending anchor, 5 tampered" in verified.stdout, verified.stdout
        assert "     0  INTACT" in verified.stdout and "     1  TAMPERED" in verified.stdout

"""
Deploy LogVault v2 and record where it lives.

    python blockchain/deploy.py                  # from any directory
    python blockchain/deploy.py --anchorer 0x..  # also allow a second anchoring key
    python blockchain/deploy.py --force          # replace a deployment that still has anchors

Writes config.DEPLOYMENT_FILE (data/deployment.json by default):
    {address, chain_id, deployed_at, deployer, deploy_block, tx_hash}
RPC URL, chain id and signing key come from config (SENTINEL_RPC_URL,
SENTINEL_CHAIN_ID, SENTINEL_ANCHOR_PRIVATE_KEY). Without a key, the first
unlocked account of a local Hardhat node is used.
"""
import argparse
import datetime
import os
import shutil
import subprocess
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "backend"))

import chain_client  # noqa: E402
import config  # noqa: E402
import state_io  # noqa: E402
from chain_client import ChainError  # noqa: E402


def ensure_artifact():
    """Compile the contract if the artifact is missing (needs `npm ci` first)."""
    if os.path.exists(config.CONTRACT_ARTIFACT):
        return
    npx = shutil.which("npx")
    if not npx or not os.path.isdir(os.path.join(config.BLOCKCHAIN_DIR, "node_modules")):
        raise ChainError(
            "The contract is not compiled. Run:\n"
            f'  cd "{config.BLOCKCHAIN_DIR}"\n  npm ci\n  npx hardhat compile')
    print("Contract artifact missing; compiling with `npx hardhat compile` ...")
    subprocess.run([npx, "hardhat", "compile"], cwd=config.BLOCKCHAIN_DIR, check=True)


def existing_deployment_in_use(w3):
    """True if deployment.json points at a live contract on this chain that already
    holds anchors. Overwriting it would orphan that evidence, so we ask for --force."""
    old = state_io.read_json(config.DEPLOYMENT_FILE)
    if not old or int(old.get("chain_id", -1)) != w3.eth.chain_id:
        return False
    try:
        address = w3.to_checksum_address(old["address"])
        if not w3.eth.get_code(address):
            return False
        contract = w3.eth.contract(address=address, abi=chain_client.load_artifact()["abi"])
        return contract.functions.batchCount().call() > 0
    except Exception:
        return False


def checked_address(address):
    """Checksummed form of `address`, or ChainError. Done BEFORE deploying, so a
    typo cannot leave a deployed contract without a deployment.json."""
    chain_client._require_web3()
    if not chain_client.Web3.is_address(address):
        raise ChainError(f"--anchorer {address!r} is not a valid Ethereum address")
    return chain_client.Web3.to_checksum_address(address)


def deploy(anchorer=None, force=False):
    """Deploy the contract and write the deployment file. Returns the record."""
    if config.CONTRACT_ADDRESS:
        # A pinned contract is never replaced from here, not even when
        # deployment.json is missing: that file is in the (untrusted) data folder.
        raise ChainError(
            f"SENTINEL_CONTRACT_ADDRESS pins the contract {config.CONTRACT_ADDRESS}. To deploy a new "
            "one, unset it, deploy, then pin the new address.")
    anchorer = checked_address(anchorer) if anchorer else None
    ensure_artifact()
    w3 = chain_client.connect_web3()
    if existing_deployment_in_use(w3) and not force:
        raise ChainError(
            f"{config.DEPLOYMENT_FILE} points at a contract that already holds anchors. "
            "Use --force to deploy a new one anyway (the old anchors stay on chain).")
    account = chain_client.signing_account(w3)
    if account is None:
        raise ChainError("No account to deploy with: set SENTINEL_ANCHOR_PRIVATE_KEY")
    deployer = chain_client.account_address(account)
    artifact = chain_client.load_artifact()

    print(f"Deploying LogVault to chain {w3.eth.chain_id} at {chain_client.redact_url(config.RPC_URL)} "
          f"from {deployer} ...")
    factory = w3.eth.contract(abi=artifact["abi"], bytecode=artifact["bytecode"])
    receipt = chain_client.send_transaction(w3, account, factory.constructor(), abi=artifact["abi"])
    address = receipt["contractAddress"]
    print(f"Deployed at {address} (block {receipt['blockNumber']}, gas {receipt['gasUsed']})")

    # Save the deployment first: if a later step fails, the contract is still known.
    record = {
        "address": address,
        "chain_id": w3.eth.chain_id,
        "deployed_at": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "deployer": deployer,
        "deploy_block": receipt["blockNumber"],
        "tx_hash": w3.to_hex(receipt["transactionHash"]),
    }
    config.ensure_data_dir()
    state_io.write_json(config.DEPLOYMENT_FILE, record)
    print(f"Deployment saved to {config.DEPLOYMENT_FILE}")

    if anchorer:
        contract = w3.eth.contract(address=address, abi=artifact["abi"])
        chain_client.send_transaction(
            w3, account, contract.functions.addAnchorer(anchorer), abi=artifact["abi"])
        print(f"Added anchorer {anchorer}")
    return record


def main(argv=None):
    parser = argparse.ArgumentParser(description="Deploy the LogVault contract.")
    parser.add_argument("--anchorer", help="extra address allowed to anchor batches")
    parser.add_argument("--force", action="store_true",
                        help="deploy even if the current deployment already holds anchors")
    args = parser.parse_args(argv)
    try:
        deploy(anchorer=args.anchorer, force=args.force)
    except (ChainError, subprocess.CalledProcessError) as e:
        print(f"ERROR: {e}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())

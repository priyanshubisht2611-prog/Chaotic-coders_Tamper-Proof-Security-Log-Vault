"""
Interface between Sentinel Vault and the LogVault smart contract.

This file is the contract between workstreams: verification_core.py and the
API call ONLY get_client() and the ChainClient methods below. Everyone else may
rely on the names, arguments and return shapes documented here.

Window states returned by check_windows():
    "MATCH"            the window is anchored and the given hash matches the anchor
    "MISMATCH"         the window is anchored but the given hash differs from it
    "NOT_ON_CHAIN"     the window is not anchored (yet)
    "MISSING_LOCALLY"  the window is anchored but was not in the hashes given
                       (its local record was deleted)

How anchoring works (details in blockchain/README.md and LogVault.sol):
    Windows are anchored in contiguous batches. Each batch stores ONE Merkle
    root over its windows; leaf = keccak256(keccak256(abi.encode(uint256 id,
    bytes32 window_hash))), sorted-pair nodes, OpenZeppelin StandardMerkleTree
    layout with leaves in window order. The functions merkle_root() and
    merkle_proof() below build exactly that tree, and the contract refuses any
    batch whose root it cannot reproduce, so the two can never disagree.

Hash formats: window hashes and Merkle roots are lowercase hex WITHOUT "0x"
(the format of hash_chain.json); addresses are checksummed and transaction
hashes are "0x"-prefixed (the format block explorers use).

Requires web3>=7,<9 (see blockchain/requirements.txt). Without it get_client()
returns (None, reason) instead of raising.
"""
import contextlib
import json
import os
from urllib.parse import urlsplit

import config
import state_io
import vault_hash

try:
    from eth_account import Account
    from eth_utils import keccak
    from web3 import Web3
    from web3.exceptions import ContractCustomError, ContractLogicError
except ImportError:  # the backend still runs (offline mode) without web3
    Account = keccak = Web3 = None
    ContractCustomError = ContractLogicError = Exception

MATCH = "MATCH"
MISMATCH = "MISMATCH"
NOT_ON_CHAIN = "NOT_ON_CHAIN"
MISSING_LOCALLY = "MISSING_LOCALLY"

# Chain ids of local development nodes (Hardhat, Ganache/anvil). Only there do we
# fall back to the node's unlocked accounts when no private key is configured.
LOCAL_DEV_CHAIN_IDS = (31337, 1337)
RPC_TIMEOUT_SECONDS = 5
# How long anchor_pending waits for another anchoring run (API or CLI) to finish
# before giving up with a ChainError. Kept short so an API request never hangs.
ANCHOR_LOCK_TIMEOUT_SECONDS = 10


class ChainError(Exception):
    """The chain or contract is unreachable or misconfigured, or a transaction
    was refused (the message says why)."""


# ---------------------------------------------------------------------------
# Merkle tree (pure functions, mirror LogVault.sol and @openzeppelin/merkle-tree)
# ---------------------------------------------------------------------------

def _require_web3():
    if Web3 is None:
        raise ChainError("web3 is not installed. Run: pip install -r blockchain/requirements.txt")


def parse_hash(value):
    """Normalise a window hash to lowercase 64-char hex without "0x".
    Raises ValueError for anything that is not a 32-byte hex hash, e.g. a
    corrupted seal in hash_chain.json."""
    if not isinstance(value, (str, bytes, bytearray)):
        raise ValueError(f"Expected a hex hash, got {type(value).__name__}")
    return vault_hash.to_bytes32(vault_hash.from_bytes32(value)).hex()


def leaf_hash(window_id, window_hash_hex):
    """Leaf of one window: keccak256(keccak256(abi.encode(uint256, bytes32))).
    abi.encode of (uint256, bytes32) is simply two 32-byte big-endian words."""
    _require_web3()
    encoded = int(window_id).to_bytes(32, "big") + vault_hash.to_bytes32(window_hash_hex)
    return keccak(keccak(encoded))


def _hash_pair(a, b):
    """Sorted-pair node hash, as OpenZeppelin MerkleProof expects."""
    return keccak(a + b) if a < b else keccak(b + a)


def _build_tree(first_window_id, window_hashes):
    """Heap-shaped tree array (root at index 0) of OpenZeppelin's
    StandardMerkleTree with sortLeaves=false: leaf i sits at index 2n-2-i and
    node k = hash_pair(tree[2k+1], tree[2k+2])."""
    n = len(window_hashes)
    if n == 0:
        raise ValueError("A Merkle tree needs at least one window")
    tree = [b""] * (2 * n - 1)
    for i, h in enumerate(window_hashes):
        tree[len(tree) - 1 - i] = leaf_hash(first_window_id + i, h)
    for k in range(n - 2, -1, -1):
        tree[k] = _hash_pair(tree[2 * k + 1], tree[2 * k + 2])
    return tree


def merkle_root(first_window_id, window_hashes):
    """Root (hex, no 0x) of the batch tree for windows first_window_id, first+1, ..."""
    return _build_tree(first_window_id, window_hashes)[0].hex()


def merkle_proof(first_window_id, window_hashes, index):
    """Proof ("0x" hex strings, leaf to root) that window first_window_id+index is in
    the batch. Pass it to LogVault.verifyWindow(windowId, windowHash, proof)."""
    tree = _build_tree(first_window_id, window_hashes)
    pos = len(tree) - 1 - index
    proof = []
    while pos > 0:
        sibling = pos - 1 if pos % 2 == 0 else pos + 1
        proof.append("0x" + tree[sibling].hex())
        pos = (pos - 1) // 2
    return proof


# ---------------------------------------------------------------------------
# Connection helpers (also used by blockchain/deploy.py and the other scripts)
# ---------------------------------------------------------------------------

def load_artifact():
    """The compiled LogVault artifact ({"abi", "bytecode", ...})."""
    path = config.CONTRACT_ARTIFACT
    if not os.path.exists(path):
        raise ChainError(
            f"Contract artifact not found at {path}. Compile it first: "
            "cd blockchain && npm ci && npx hardhat compile")
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def redact_url(url):
    """scheme://host[:port] only. Hosted RPC URLs usually carry the provider's
    API key in the path or query (e.g. .../v2/<key>), and our error messages
    reach the public /api/status route, so they must never show the full URL."""
    try:
        parts = urlsplit(str(url))
        host = parts.hostname or ""
        if ":" in host:              # IPv6 literal
            host = f"[{host}]"
        port = f":{parts.port}" if parts.port else ""
    except ValueError:
        return "<invalid RPC URL>"
    if not parts.scheme or not host:
        return "<RPC URL>"
    return f"{parts.scheme}://{host}{port}"


def safe_message(error):
    """str(error) with the configured RPC URL redacted. requests/web3 errors
    often quote the full request URL ("... for url: https://host/v2/<key>"),
    and some quote only its path ("Max retries exceeded with url: /v2/<key>"),
    so the path, query and user name/password are removed wherever they appear."""
    text = str(error)
    url = str(config.RPC_URL or "")
    if not url:
        return text
    text = text.replace(url.rstrip("/"), redact_url(url))
    try:
        parts = urlsplit(url)
        secrets = [parts.path + ("?" + parts.query if parts.query else ""),
                   parts.path, parts.query, parts.username, parts.password]
    except ValueError:
        return text
    # Longest first, so "/v2/KEY?x=1" is removed before "/v2/KEY".
    for secret in sorted({s for s in secrets if s and s.strip("/")}, key=len, reverse=True):
        text = text.replace(secret, "<redacted>")
    return text


def connect_web3(rpc_url=None):
    """A connected Web3 instance for config.RPC_URL, or ChainError."""
    _require_web3()
    url = rpc_url or config.RPC_URL
    shown = redact_url(url)
    w3 = Web3(Web3.HTTPProvider(url, request_kwargs={"timeout": RPC_TIMEOUT_SECONDS}))
    if not w3.is_connected():
        raise ChainError(
            f"Cannot reach the blockchain node at {shown}. "
            "For local development start one with: cd blockchain && npx hardhat node")
    expected = config.EXPECTED_CHAIN_ID
    if expected is not None and w3.eth.chain_id != expected:
        raise ChainError(
            f"The node at {shown} is chain {w3.eth.chain_id}, but SENTINEL_CHAIN_ID is {expected}")
    return w3


def signing_account(w3):
    """Who signs transactions:
    - SENTINEL_ANCHOR_PRIVATE_KEY if set (works on any network), else
    - the node's first unlocked account, but only on a local dev chain, else
    - None (the client can still read and verify, but not anchor).
    Raises ChainError if SENTINEL_ANCHOR_PRIVATE_KEY is set but malformed; the
    message never contains the key itself."""
    if config.ANCHOR_PRIVATE_KEY:
        try:
            return Account.from_key(config.ANCHOR_PRIVATE_KEY)
        except Exception:
            # `from None`: the original error could quote (part of) the key.
            raise ChainError(
                "SENTINEL_ANCHOR_PRIVATE_KEY is not a valid private key "
                "(expected 64 hex characters, optionally with 0x)") from None
    if w3.eth.chain_id in LOCAL_DEV_CHAIN_IDS:
        accounts = w3.eth.accounts
        if accounts:
            return accounts[0]
    return None


def account_address(account):
    return account if isinstance(account, str) else account.address


def send_transaction(w3, account, tx_builder, abi=None):
    """Send a contract call or deployment and wait for it to be mined.

    tx_builder: a web3 ContractFunction or ContractConstructor (anything with
    .transact / .build_transaction). Signs locally when `account` is a key
    (LocalAccount), otherwise lets the node sign with the unlocked address.
    Returns the receipt. Raises ChainError with the decoded custom error
    (e.g. "NotAnchorer(0x...)") if the contract rejects the call."""
    if account is None:
        raise ChainError(
            "No account to sign with: set SENTINEL_ANCHOR_PRIVATE_KEY "
            "(the node has no unlocked accounts or is not a local dev chain)")
    sender = account_address(account)
    try:
        if isinstance(account, str):
            tx_hash = tx_builder.transact({"from": sender})
        else:
            tx = tx_builder.build_transaction({
                "from": sender,
                "nonce": w3.eth.get_transaction_count(sender, "pending"),
                "chainId": w3.eth.chain_id,
            })
            signed = account.sign_transaction(tx)
            tx_hash = w3.eth.send_raw_transaction(signed.raw_transaction)
        receipt = w3.eth.wait_for_transaction_receipt(tx_hash, timeout=120)
    except (ContractCustomError, ContractLogicError) as e:
        raise ChainError(f"Transaction rejected by the contract: {explain_revert(e, abi)}") from e
    except Exception as e:   # e.g. insufficient funds, nonce too low, node went away
        raise ChainError(f"Transaction failed: {type(e).__name__}: {safe_message(e)}") from e
    if receipt["status"] != 1:
        raise ChainError(f"Transaction {Web3.to_hex(tx_hash)} reverted")
    return receipt


def explain_revert(error, abi=None):
    """Turn web3's raw custom-error data ("0x1c3b...") into "ErrorName(args)"."""
    data = getattr(error, "data", None)
    if isinstance(data, dict):
        data = data.get("data")
    if not (isinstance(data, str) and data.startswith("0x") and len(data) >= 10 and abi):
        return str(error)
    from eth_abi import decode
    for item in abi:
        if item.get("type") != "error":
            continue
        types = [inp["type"] for inp in item.get("inputs", [])]
        signature = f"{item['name']}({','.join(types)})"
        if keccak(text=signature)[:4].hex() == data[2:10].lower():
            args = decode(types, bytes.fromhex(data[10:])) if types else ()
            shown = [("0x" + a.hex()) if isinstance(a, bytes) else str(a) for a in args]
            return f"{item['name']}({', '.join(shown)})"
    return str(error)


# ---------------------------------------------------------------------------
# The client
# ---------------------------------------------------------------------------

class ChainClient:
    """A connected LogVault contract. Obtain one with get_client()."""

    chain_id = None       # int
    address = None        # checksum address string
    signer_error = None   # why there is no signer (e.g. malformed key), or None

    def __init__(self, w3, contract, account=None, deploy_block=0, signer_error=None):
        self.w3 = w3
        self.contract = contract
        self.account = account            # LocalAccount, unlocked address, or None (read-only)
        self.deploy_block = deploy_block  # where to start scanning for events
        self.signer_error = signer_error
        self.chain_id = w3.eth.chain_id
        self.address = contract.address

    # ---- reading --------------------------------------------------------

    def anchored_batches(self):
        """All anchored batches, oldest first:
        [{"batch_id": int, "first_window_id": int, "last_window_id": int,
          "merkle_root": hex, "anchored_at": int (unix), "anchored_by": address,
          "last_window_hash": hex}]"""
        batches = []
        for batch_id in range(self.contract.functions.batchCount().call()):
            root, last_hash, first, last, anchored_at, anchored_by = \
                self.contract.functions.getBatch(batch_id).call()
            batches.append({
                "batch_id": batch_id,
                "first_window_id": first,
                "last_window_id": last,
                "merkle_root": vault_hash.from_bytes32(root),
                "anchored_at": anchored_at,
                "anchored_by": anchored_by,
                "last_window_hash": vault_hash.from_bytes32(last_hash),
            })
        return batches

    def next_window_id(self):
        """The first window id that is not anchored yet."""
        return self.contract.functions.nextWindowId().call()

    def batch_window_hashes(self):
        """{batch_id: [window hash hex, ...]} read back from BatchAnchored events.
        Used only to pinpoint WHICH window of a batch changed; the stored root
        stays the authority (see check_windows)."""
        logs = self.contract.events.BatchAnchored.get_logs(from_block=self.deploy_block)
        return {
            log["args"]["batchId"]: [vault_hash.from_bytes32(h) for h in log["args"]["windowHashes"]]
            for log in logs
        }

    def check_windows(self, window_hashes):
        """window_hashes: {window_id: current hex hash recomputed from the logs}.
        A value of None means "the record exists but its hash cannot be
        recomputed" (e.g. log lines gone) and is treated like a missing window.
        A value that is not a 32-byte hex hash (corrupted seal) is never a
        MATCH: it is MISMATCH for anchored windows, NOT_ON_CHAIN otherwise.

        Returns {window_id: {"state": MATCH|MISMATCH|NOT_ON_CHAIN|MISSING_LOCALLY,
                             "batch_id": int | None,
                             "anchored_hash": hex | None}}
        covering every id in window_hashes AND every anchored window id.

        For each batch the Merkle root of the given hashes is compared with the
        on-chain root: equal means every window MATCHes. Otherwise the per-window
        hashes from the BatchAnchored event (checked against the root first)
        tell exactly which windows differ. If those cannot be read, every window
        of the batch is reported MISMATCH with anchored_hash None."""
        given, unparsable = {}, set()
        for k, v in window_hashes.items():
            w = int(k)
            if v is None or v == "":
                given[w] = None
                continue
            try:
                given[w] = parse_hash(v)
            except ValueError:
                # A corrupted seal is evidence of tampering, not a crash: the
                # window is present but can never MATCH its anchor.
                given[w] = str(v)
                unparsable.add(w)
        result = {}
        batches = self.anchored_batches()
        event_hashes = None   # fetched lazily: only needed when a root differs

        for batch in batches:
            first, last = batch["first_window_id"], batch["last_window_id"]
            ids = range(first, last + 1)
            local = [given.get(w) for w in ids]

            all_valid = None not in local and not unparsable.intersection(ids)
            if all_valid and merkle_root(first, local) == batch["merkle_root"]:
                for w, h in zip(ids, local):
                    result[w] = {"state": MATCH, "batch_id": batch["batch_id"], "anchored_hash": h}
                continue

            if event_hashes is None:
                try:
                    event_hashes = self.batch_window_hashes()
                except Exception:
                    event_hashes = {}
            anchored = event_hashes.get(batch["batch_id"])
            if anchored is not None and (len(anchored) != len(ids)
                                         or merkle_root(first, anchored) != batch["merkle_root"]):
                anchored = None   # never trust event data that does not reproduce the root

            for i, w in enumerate(ids):
                anchored_hash = anchored[i] if anchored else None
                if local[i] is None:
                    state = MISSING_LOCALLY
                elif w in unparsable:
                    state = MISMATCH
                elif anchored_hash is not None and local[i] == anchored_hash:
                    state = MATCH
                else:
                    state = MISMATCH
                result[w] = {"state": state, "batch_id": batch["batch_id"], "anchored_hash": anchored_hash}

        for w in given:
            if w not in result:
                result[w] = {"state": NOT_ON_CHAIN, "batch_id": None, "anchored_hash": None}
        return result

    # ---- writing --------------------------------------------------------

    def anchor_pending(self, chain_entries):
        """Anchor every entry of hash_chain.json that is not anchored yet, as one
        Merkle batch per call. chain_entries: the list from hash_chain.json.
        Returns {"anchored": [window_id, ...], "batch_id": int | None, "tx_hash": hex | None}.

        Raises ChainError and anchors nothing if the local chain conflicts with
        what is already anchored (a sealed hash differs from its anchor, the
        pending windows do not start right after the anchored ones, or they do
        not link to the last anchored hash / to each other). Anchoring a forked
        history would make the tampering permanent."""
        entries = sorted(chain_entries, key=lambda e: int(e["window_id"]))
        with self._anchoring_lock():
            next_id = self.next_window_id()
            anchored_part = {int(e["window_id"]): e["window_hash"]
                             for e in entries if int(e["window_id"]) < next_id}
            conflicts = sorted(w for w, s in self.check_windows(anchored_part).items()
                               if s["state"] == MISMATCH)
            if conflicts:
                raise ChainError(
                    f"Refusing to anchor: local window(s) {conflicts} differ from their on-chain anchor")

            pending = [e for e in entries if int(e["window_id"]) >= next_id]
            if not pending:
                return {"anchored": [], "batch_id": None, "tx_hash": None}
            self._check_pending_links(pending, next_id)

            ids = [int(e["window_id"]) for e in pending]
            hashes = []
            for e in pending:
                try:
                    hashes.append(parse_hash(e["window_hash"]))
                except ValueError:
                    raise ChainError(
                        f"Refusing to anchor: window {e['window_id']} has a malformed "
                        "window_hash in hash_chain.json") from None
            if self.account is None and self.signer_error:
                raise ChainError(f"Cannot anchor: {self.signer_error}")
            root = merkle_root(ids[0], hashes)
            call = self.contract.functions.anchorBatch(
                ids[0], ids[-1], vault_hash.to_bytes32(root), vault_hash.to_bytes32(hashes[-1]),
                [vault_hash.to_bytes32(h) for h in hashes])
            receipt = send_transaction(self.w3, self.account, call, abi=self.contract.abi)
            events = self.contract.events.BatchAnchored().process_receipt(receipt)
            batch_id = events[0]["args"]["batchId"] if events else self.contract.functions.batchCount().call() - 1
            return {"anchored": ids, "batch_id": batch_id, "tx_hash": Web3.to_hex(receipt["transactionHash"])}

    @contextlib.contextmanager
    def _anchoring_lock(self):
        """Serialise anchoring between processes (API + CLI) on this machine.
        Only a failure to GET the lock becomes a ChainError: a long-running
        anchor holds it until its receipt arrives, which can take far longer
        than the lock timeout on a real network."""
        stack = contextlib.ExitStack()
        try:
            stack.enter_context(state_io.locked(config.DEPLOYMENT_FILE,
                                                timeout=ANCHOR_LOCK_TIMEOUT_SECONDS))
        except TimeoutError:
            raise ChainError(
                "Another anchoring run is in progress (the anchoring lock is held); "
                "try again when it has finished") from None
        with stack:
            yield

    def _check_pending_links(self, pending, next_id):
        """Pending windows must be next_id, next_id+1, ... and each must chain
        to the previous one (the first to the last anchored window hash)."""
        if int(pending[0]["window_id"]) != next_id:
            raise ChainError(
                f"Refusing to anchor: the chain contract expects window {next_id} next, "
                f"but the first pending local window is {pending[0]['window_id']}")
        if next_id == 0:
            expected_prev = vault_hash.GENESIS_HASH
        else:
            batch_count = self.contract.functions.batchCount().call()
            expected_prev = vault_hash.from_bytes32(
                self.contract.functions.getBatch(batch_count - 1).call()[1])
        for offset, entry in enumerate(pending):
            if int(entry["window_id"]) != next_id + offset:
                raise ChainError(
                    f"Refusing to anchor: local windows are not contiguous at {entry['window_id']}")
            if vault_hash.from_bytes32(entry["previous_hash"]) != expected_prev:
                raise ChainError(
                    f"Refusing to anchor: window {entry['window_id']} does not link to the "
                    "previous window hash (the local chain was rewritten or forked)")
            expected_prev = vault_hash.from_bytes32(entry["window_hash"])


def contract_expected():
    """True if a contract is configured (SENTINEL_CONTRACT_ADDRESS is set, or
    deployment.json exists), so a missing chain is an error, not a local-only vault."""
    return bool(config.CONTRACT_ADDRESS) or os.path.exists(config.DEPLOYMENT_FILE)


def _contract_location():
    """(checksum address, chain id or None, deploy block) of the contract to use,
    or raise ChainError. SENTINEL_CONTRACT_ADDRESS, when set, wins: deployment.json
    may then only confirm it (it lives in the data folder, which is not trusted)."""
    deployment = state_io.read_json(config.DEPLOYMENT_FILE)
    pinned = config.CONTRACT_ADDRESS
    if pinned:
        if not Web3.is_address(pinned):
            raise ChainError("SENTINEL_CONTRACT_ADDRESS is not a valid address")
        pinned = Web3.to_checksum_address(pinned)
    if not deployment:
        if pinned:
            return pinned, None, 0
        raise ChainError("Contract not deployed yet. Run: python blockchain/deploy.py")
    try:
        address = Web3.to_checksum_address(deployment["address"])
        deployed_chain = int(deployment["chain_id"])
        deploy_block = int(deployment.get("deploy_block", 0))
    except (AttributeError, KeyError, TypeError, ValueError):
        raise ChainError(f"{config.DEPLOYMENT_FILE} is invalid. Redeploy with: python blockchain/deploy.py") from None
    if pinned and address != pinned:
        raise ChainError(
            f"{config.DEPLOYMENT_FILE} points at {address}, but SENTINEL_CONTRACT_ADDRESS pins {pinned}; "
            "refusing to verify against a contract that is not pinned")
    return address, deployed_chain, deploy_block


def get_client():
    """Return (ChainClient, None) when the chain and a deployed contract are
    reachable, else (None, "human-readable reason"). Never raises.

    The contract is SENTINEL_CONTRACT_ADDRESS if set (see config.py), else the
    one in config.DEPLOYMENT_FILE ({address, chain_id, deploy_block, ...}
    written by blockchain/deploy.py). Checks that the node is that chain and
    that a LogVault v2 contract really lives at the address."""
    if Web3 is None:
        return None, "web3 is not installed. Run: pip install -r blockchain/requirements.txt"
    try:
        address, deployed_chain, deploy_block = _contract_location()
        w3 = connect_web3()
        if deployed_chain is None:
            deployed_chain = w3.eth.chain_id
        if w3.eth.chain_id != deployed_chain:
            return None, (f"The node is chain {w3.eth.chain_id} but the contract was deployed on chain "
                          f"{deployed_chain}. Point SENTINEL_RPC_URL at the right node or redeploy.")
        if not w3.eth.get_code(address):
            return None, (f"No contract code at {address} on chain {deployed_chain}. A local Hardhat node "
                          "forgets everything when restarted; redeploy with: python blockchain/deploy.py")

        contract = w3.eth.contract(address=address, abi=load_artifact()["abi"])
        try:
            contract.functions.nextWindowId().call()
        except Exception:
            return None, (f"The contract at {address} is not a LogVault v2 contract (old version?). "
                          "Redeploy with: python blockchain/deploy.py")
        # A bad signing key must not switch off verification: fall back to a
        # read-only client that explains the problem when asked to anchor.
        try:
            account, signer_error = signing_account(w3), None
        except ChainError as e:
            account, signer_error = None, str(e)
        client = ChainClient(w3, contract, account, deploy_block, signer_error=signer_error)
        return client, None
    except ChainError as e:
        return None, safe_message(e)
    except Exception as e:   # never let a chain problem crash the API
        return None, f"Blockchain unavailable: {type(e).__name__}: {safe_message(e)}"


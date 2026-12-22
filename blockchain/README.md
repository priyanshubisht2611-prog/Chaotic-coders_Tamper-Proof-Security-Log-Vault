# Sentinel Vault: on-chain anchoring (LogVault v2)

The backend seals the security log into numbered **windows**. Each window has a
SHA-256 hash that also covers the previous window's hash (`backend/vault_hash.py`).
This folder makes those hashes tamper-evident by committing them to a blockchain:
once a window is anchored, nobody (including an admin with full access to the
server) can change its log lines, its sealed hash or delete its record without
`verify_onchain.py` noticing.

## How it works

- **Batches.** Instead of one transaction per window, all windows sealed since
  the last anchor are committed together as one **Merkle root**
  (`anchorBatch`). One batch costs roughly the same gas whether it holds 5 or
  50 windows.
- **Append-only.** A batch must start at `nextWindowId`, so batches cover
  windows 0, 1, 2, ... with no gaps, overlaps or rewrites.
- **Access control.** Only the owner's allow-listed **anchorers** can anchor.
  The owner (deployer) can `addAnchorer` / `removeAnchorer` (for example to
  rotate a server key) and hand over ownership in two steps
  (`transferOwnership` + `acceptOwnership`).
- **Event with every hash.** `BatchAnchored` contains the range, root, last
  window hash, anchorer, timestamp and every window hash of the batch, so a
  verifier can tell exactly *which* window changed, not just "the batch differs".

### The Merkle tree (exact construction)

The same tree is built by `contracts/LogVault.sol` (`computeRoot`),
`backend/chain_client.py` (`merkle_root`, `merkle_proof`) and
OpenZeppelin's `StandardMerkleTree.of(values, ["uint256", "bytes32"], { sortLeaves: false })`:

```
leaf(windowId, windowHash) = keccak256( keccak256( abi.encode(uint256 windowId, bytes32 windowHash) ) )

n leaves, in window order, stored in an array `tree` of length 2n-1:
    tree[2n-2-i] = leaf of window (firstWindowId + i)
    tree[k]      = hashPair(tree[2k+1], tree[2k+2])   for k = n-2 ... 0
    root         = tree[0]
hashPair(a, b) = keccak256(min(a,b) ++ max(a,b))      (sorted pair, as OpenZeppelin MerkleProof expects)
```

- The double hash keeps a 64-byte leaf from being confused with an internal node.
- The window id is inside the leaf, so a proof for window 3 cannot be reused for window 7.
- The contract recomputes the root from the window hashes it receives and
  reverts with `RootMismatch` if it differs from the root the client sent, so
  the Python and Solidity trees can never silently disagree.
- `verifyWindow(windowId, windowHash, proof)` checks one window with a proof
  from `chain_client.merkle_proof(...)`.
- `test/merkle_vectors.json` holds known-answer roots and proofs from the JS
  library; both the Hardhat tests and `backend/tests/test_chain_merkle.py` check them.

### What verification reports

`blockchain/verify_onchain.py` prints the same report as `backend/verify.py` and
`/api/status` (it calls `verification_core.get_report()`), with the window
statuses `INTACT`, `TAMPERED`, `MISSING` and `PENDING_ANCHOR` described in
[docs/API.md](../docs/API.md). The only difference: it needs the chain and
exits with `2` when it cannot reach it, where `verify.py` falls back to the
local seals.

Underneath, `chain_client.check_windows()` compares hashes with the anchors and
returns these states per window:

| state | meaning |
|---|---|
| `MATCH` | the given hash equals the anchored hash |
| `MISMATCH` | the window is anchored, but the given hash differs from the anchor |
| `MISSING_LOCALLY` | the window is anchored but no hash was given for it (its record or log lines are gone) |
| `NOT_ON_CHAIN` | not anchored yet |

For each batch the root of the local hashes is compared first; only when it
differs are the per-window hashes from the event used (after checking that they
reproduce the stored root) to pinpoint the changed windows.

## Setup and use

Requirements: Node.js 22.18+ and Python 3.10+.

```bash
# once
cd blockchain
npm ci                       # exact versions from package-lock.json
npx hardhat compile          # -> artifacts/contracts/LogVault.sol/LogVault.json
python -m pip install -r requirements.txt     # web3>=7,<9 (tested with 8.0.0)

# terminal A: a local chain (in-memory: restarting it forgets the contract)
npx hardhat node             # http://127.0.0.1:8545, chain id 31337

# terminal B: these work from ANY directory
python blockchain/deploy.py          # writes data/deployment.json
python blockchain/anchor_to_chain.py # anchors all pending windows as one batch
python blockchain/verify_onchain.py  # exit 0 = nothing TAMPERED or MISSING
```

`deploy.py` compiles the contract itself if the artifact is missing and
`node_modules` exists. It refuses to replace a deployment that already holds
anchors unless you pass `--force` (the old anchors stay on chain, but the
backend would stop looking at them).

**Pin the contract** for any vault you rely on: `export
SENTINEL_CONTRACT_ADDRESS=<address printed by deploy.py>` (in the service's
environment, not in the data folder). `deployment.json` lives in the data
folder, so whoever can write that folder could delete it (the vault then looks
"not deployed" and deleted windows go unreported) or point it at a contract they
deployed themselves (rewritten logs then verify). With the pin, `get_client()`
uses the pinned address even without `deployment.json`, refuses a
`deployment.json` that names another address, and `deploy.py` refuses to
deploy at all (unset the pin to deploy a new contract on purpose).

Exit codes of `anchor_to_chain.py` / `verify_onchain.py`: `0` ok, `1` refused or
tampering found, `2` chain or contract not reachable.

### Configuration (environment variables, see `backend/config.py`)

| variable | default | purpose |
|---|---|---|
| `SENTINEL_DATA_DIR` | `<repo>/data` | `hash_chain.json`, `logs.txt`, `deployment.json` |
| `SENTINEL_RPC_URL` | `http://127.0.0.1:8545` | JSON-RPC endpoint |
| `SENTINEL_CHAIN_ID` | unset | if set, refuse to talk to any other chain |
| `SENTINEL_ANCHOR_PRIVATE_KEY` | unset | key that signs deploy/anchor transactions |
| `SENTINEL_CONTRACT_ADDRESS` | unset | the contract to verify against, pinned outside the data folder |

Without `SENTINEL_ANCHOR_PRIVATE_KEY` the first unlocked account of the node is
used, **only** on local dev chains (31337 / 1337). Never commit a real key; put
it in your shell environment or a git-ignored `.env` (see `.env.example`).
A malformed key does not switch verification off: the client stays read-only
and anchoring fails with a clear message (the key itself is never printed).
Error messages show the RPC URL only as `scheme://host[:port]`, because hosted
RPC URLs often carry an API key in the path and these messages reach the
public `/api/status` route.

### Trust model and limits

- Anchoring makes a window permanent only from the moment it is anchored. Run
  `anchor_to_chain.py` often (every N windows or minutes): a window that is
  sealed but not yet anchored can still be rewritten locally.
- `anchor_to_chain.py` refuses to anchor if the pending windows' logs no longer
  match their seals, or if the local chain conflicts with the anchors (rewritten
  seal, gap, `previous_hash` not linking to the last anchored hash).
- A reset (`live_demo.archive_and_reset()`, the `reset_demo` action) keeps the
  on-chain sequence going on the same contract: window ids continue, and the
  first window of the new run links to the archived run's last window hash
  (`last_window_hash` in `data/archived_runs.json`, the anchored `lastWindowHash`
  when that run was anchored). If the archived run has windows that were never
  anchored, `anchor_to_chain.py` and `hash_windows.py` anchor them first, from the
  archive folder (their logs are checked against their seals there too), in the
  same batch as the new windows. If such a window's record or archive folder is
  gone, anchoring stops at the gap instead of skipping it.
- The anchorer is trusted to send the correct hashes; access control limits who
  that is. The contract cannot check the SHA-256 window hashes themselves.
- Windows are consecutive slices of `logs.txt` (`num_lines` each), and every
  verifier, `anchor_to_chain.py` and `verify_onchain.py` included, reads them at
  those fixed positions (`verification_core.recompute_local`, bytes split on
  `\n` only, like the sealer). A deleted or inserted line therefore marks its
  window and every later window TAMPERED, because their lines moved; the first
  TAMPERED window is where the change happened. (An earlier version searched for
  each window's seal at a shifted offset to name only one window, but that also
  accepted a forged line inserted *between* two windows.) The one exception is
  a gap in the window ids: the deleted record is reported (`MISSING`, or "Chain
  broken" offline), and the next window's lines are looked for behind the
  deleted window's lines, which are still in `logs.txt`. A seal that is not
  valid hex is reported as TAMPERED, not a crash.
- Neither `num_lines` nor `previous_hash` is part of the Merkle leaf (leaf =
  window id + window hash). The window hash itself commits to `previous_hash`,
  and `anchor_pending` refuses pending windows that do not link to the last
  anchored hash, but the contract cannot check that link: an anchorer key that
  is compromised could anchor an unlinked sequence.
- Only one anchoring run at a time: a second run (API + CLI) waits up to 10 s
  for the lock and then fails with "Another anchoring run is in progress".

## Tests

```bash
cd blockchain && npm test        # Hardhat (node:test + viem): 14 tests
# from the repo root, Python side (integration tests need `npx hardhat node`):
python -m pytest backend/tests/test_chain_merkle.py backend/tests/test_chain_client.py backend/tests/test_chain_integration.py
```

Regenerate the shared Merkle vectors after changing the tree with `npm run vectors`.

## Gas (Hardhat node, optimizer on)

| | gas |
|---|---|
| deploy | ~1,045,000 |
| first batch, 1 window | ~165,000 |
| first batch, 5 windows | ~175,000 (~35,000 per window) |
| first batch, 32 windows | ~238,000 (~7,400 per window) |
| first batch, 128 windows | ~464,000 (~3,600 per window) |

The old contract spent ~140,000 gas on every single window.

## Dependencies and audit

Versions are locked in `package-lock.json`; use `npm ci`. Solidity is pinned to
0.8.34 in both the pragma and `hardhat.config.ts` (EVM target `cancun`).
`uuid` is overridden to `^11.1.1` to fix the moderate advisory in
`@openzeppelin/merkle-tree`'s dependencies. `npm audit` still reports the high
`zod < 4.6.6` advisory (GHSA-mrhx-c7xc-m3w5) inside Hardhat itself: there is no
patched zod 3.x, and forcing zod 4 breaks Hardhat's config validation. It is a
development-only dependency that only validates our own config file; upgrade
Hardhat once it ships with a patched zod.

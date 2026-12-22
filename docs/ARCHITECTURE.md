# Sentinel Vault architecture

This describes the code as it is. The HTTP contract between the backend and the
frontend is [API.md](API.md); the contract and Merkle construction are in
[../blockchain/README.md](../blockchain/README.md).

## Data flow

```
log_generator.py ──append whole lines──▶ logs.txt
                                            │
hash_windows.py (every SENTINEL_WINDOW_SECONDS, on wall-clock boundaries)
  seal: new complete lines → window_hash v2 → append record to hash_chain.json
  anchor: chain_client.anchor_pending() → LogVault.anchorBatch(first, last, root, lastHash, hashes)
                                            │
verification_core.get_report()  ◀── logs.txt + hash_chain.json + LogVault (roots, events)
  │            │                 │
  ▼            ▼                 ▼
/api/status   backend/verify.py  blockchain/verify_onchain.py (same report; needs the chain)
  │
React dashboard (Vite dev server :3000 proxies /api to Flask :5000)
```

Runtime state is in one folder, `config.DATA_DIR` (`data/` by default,
`SENTINEL_DATA_DIR` to override): `logs.txt`, `hash_chain.json`, `hash_state.json`
(a cache), `deployment.json`, `api_keys.json` (path overridable with
`SENTINEL_API_KEYS_FILE`), `pending_approvals.json`, `audit_log.jsonl`,
`archived_runs.json`, `cloud_sync_state.json`, `fcm_tokens.json`, `archive/`.
`scripts/dev.sh` and `dev.ps1` set the data folder to `data/dev` but keep the keys
in `data/api_keys.json` and write the service logs to `data/logs/`.
Every read-modify-write goes through `state_io`: atomic writes (temp file +
`os.replace`) under a cross-process file lock.

## Components

### Shared foundations (`backend/`)

- **`config.py`**: every path and setting, from environment variables with local
  defaults (documented in `backend/.env.example`). Scripts work from any directory.
- **`vault_hash.py`**: the only window hash. v2 =
  `sha256(canonical JSON {"v": 2, "prev": <hex>, "lines": [...]})`; lines are split
  on `\n` only, one line ending is removed, the original bytes are kept
  (`surrogateescape`). v1 (`sha256(prev + "".join(stripped lines))`) is kept only to
  verify old chains. Genesis previous hash: 64 zeros (only the first window of a
  vault that was never reset uses it; see the sealer below).

### Sealer: `hash_windows.py`

Takes the complete lines appended since the last window and appends a record
`{window_id, timestamp, window_start, window_end, num_lines, lines, previous_hash,
window_hash, hash_version: 2}` to `hash_chain.json`. The chain file is the source
of truth (lines already sealed = sum of `num_lines`, or wherever the newest
window's lines are now if lines were deleted or inserted before it);
`hash_state.json` (byte position, next id, last window hash) is a cache that is
repaired when it lags behind the chain. It never lowers the next id: when it
remembers windows whose records were deleted, the sealer continues after them
and links to the deleted window's hash. Window ids are never reused, also not after a reset
(`archived_runs.json` records each archived run's id range), and the hash chain
does not restart: the first window after a reset links to the archived run's last
window hash (`last_window_hash` in `archived_runs.json`), because the contract's
sequence is append-only and contiguous. After each seal it
calls `chain_client.get_client()` and, if a chain is available, anchors all pending
windows, starting with any windows of archived runs that were never anchored
(`hash_windows.chain_for_anchoring`). `--once` seals once and exits, `--no-anchor` skips anchoring.

### Contract: `blockchain/contracts/LogVault.sol`

Solidity 0.8.34, EVM target `cancun`. `Ownable2Step` owner plus an anchorer
allow-list. `anchorBatch` accepts a contiguous range starting at `nextWindowId`,
recomputes the Merkle root from the window hashes it is given and reverts on a
mismatch, stores one root per batch and emits `BatchAnchored` with every window
hash. Views: `getBatch`, `batchCount`, `batchOfWindow`, `nextWindowId`,
`verifyWindow`, `leafHash`, `computeRoot`. Tested by 14 Hardhat tests, including
known-answer Merkle vectors shared with the Python tests.

### Chain client: `backend/chain_client.py`

- `get_client()` returns `(client, None)` or `(None, reason)` and never raises. It
  uses `SENTINEL_CONTRACT_ADDRESS` when set (and refuses a `deployment.json` that
  names another address), else `deployment.json`; it checks the node's chain id (and `SENTINEL_CHAIN_ID`),
  that code exists at the address and that it is a v2 contract. It signs with
  `SENTINEL_ANCHOR_PRIVATE_KEY`, or on a local dev chain (31337/1337) with the
  node's first unlocked account. A malformed key gives a read-only client.
- `merkle_root` / `merkle_proof` build the same tree as the contract.
- `check_windows(hashes)` compares each batch's root with the root of the local
  hashes; when they differ it uses the hashes from the `BatchAnchored` event (after
  checking they reproduce the root) to name the changed windows. Results:
  `MATCH`, `MISMATCH`, `MISSING_LOCALLY`, `NOT_ON_CHAIN`.
- `anchor_pending(entries)` anchors under a lock and refuses when the pending
  windows do not start at `nextWindowId`, are not contiguous, or do not link to the
  last anchored hash. RPC URLs in messages are reduced to `scheme://host[:port]`.
- `blockchain/deploy.py`, `anchor_to_chain.py`, `verify_onchain.py` are CLIs over
  this client. `anchor_to_chain.py` checks pending windows with the verifier's own
  `verification_core.recompute_local`, and `verify_onchain.py` prints
  `verification_core.get_report()`, so there is one recomputation for every
  path. Exit codes: `deploy.py` 0 ok, 1 any error (an unreachable node
  included); `anchor_to_chain.py` 0 ok or nothing to anchor, 1 refused or unreadable local
  chain, 2 chain or contract unreachable; `verify_onchain.py` 0 nothing TAMPERED or
  MISSING, 1 tampering or unreadable state, 2 chain unavailable.

### Verifier: `backend/verification_core.py`

`get_report()` returns the `/api/status` body. Under the chain lock it reads the
chain, the logs and `archived_runs.json`, recomputes every window from the
current lines (windows are consecutive slices of `logs.txt`, read at fixed
positions: a deleted or inserted line also marks every later window TAMPERED,
because a search for shifted windows would accept a line forged between two
windows; only after a gap in the window ids, i.e. a deleted record that is
reported itself, are the next window's lines looked for behind the deleted
window's lines), checks the chain
structure (the first window at the expected id, linked to the genesis hash or,
after a reset, to the archived run's last window hash; consecutive ids;
`previous_hash` links) and,
with a chain client, compares each window with its anchor:
`INTACT`, `TAMPERED` (logs changed, or the local seal differs from the anchor),
`MISSING` (anchored but the record or lines are gone), `PENDING_ANCHOR`. Without
a chain, a match with the local seal is `PENDING_ANCHOR`, never `INTACT`. A
malformed record is `TAMPERED` on its own. Anchored windows of archived runs are
re-checked against their archive folder and left out only while they are
`INTACT` there; tampered or missing archived windows are always reported
(`archived_runs.json` is in the data folder, so it cannot be allowed to excuse
anything). `backend/verify.py` prints the same report and exits 1 on `TAMPERED`,
`MISSING` or unreadable state, and 2 when a contract is configured but the
chain cannot be checked (then `chain.reason` starts with "Contract configured
but unavailable, anchors NOT checked").

### API: `backend/dashboard_app.py`

Flask app on `SENTINEL_HOST:SENTINEL_PORT` (default `127.0.0.1:5000`, debug off).
Routes and shapes are in [API.md](API.md). JSON errors never include tracebacks;
CORS is allowed only for `SENTINEL_CORS_ORIGINS` (the Vite dev server by
default). When `frontend/dist` exists it also serves the built React app.

### Authentication and roles: `api_auth.py`, `manage_keys.py`

Principals live in `api_keys.json` as `{name, role, key_sha256}`; keys are
compared with `hmac.compare_digest` and accepted only in the `X-API-Key` header
(query-string keys are rejected). Roles: `viewer < operator < admin`;
`@require_role` answers 401 (no or unknown key) or 403 (role too low), and lets
CORS preflight through. `manage_keys.py add|list|rotate|remove` prints a new key
once; keys are never sent over HTTP.

### Dual custody: `dual_custody.py`

An operator or admin requests an action (`reset_demo`, `purge_archive`,
`rotate_keys`); a different admin approves it within `SENTINEL_APPROVAL_TTL_SECONDS`
(900) and the handler runs at once. Self-approval, expired and already decided
requests answer 409. Identities come from the authenticated key, never from the
request body. `reset_demo` calls `live_demo.archive_and_reset()`, which moves the
vault files to `archive/<UTC timestamp>/` (keys, audit trail, approvals, push
tokens, deployment and `archived_runs.json` stay) and records the run's id range
and last window hash in `archived_runs.json`. `purge_archive` is the only
code path that deletes archived evidence. It keeps archive folders whose windows
are not all anchored yet (they are needed to anchor them; a missing one makes
anchoring stop with an error naming the folder), and anchored windows of a
purged folder are reported `MISSING` ("archive folder is gone") from then on. `rotate_keys` only revokes; the owner
makes a new key with `manage_keys.py rotate`. Every decision is audited.

### Audit trail: `audit_trail.py`

`audit_log.jsonl`, one entry per API action:
`{seq, timestamp, actor, role, action, details, source_ip, prev_hash, entry_hash}`,
`entry_hash = sha256(canonical JSON without entry_hash)`. `verify_audit()`
reports the first broken entry. The hash has no secret key and the latest
`entry_hash` is not anchored, so this only catches careless edits: whoever can
write the file can change an entry and recompute the later hashes, or truncate
or rewrite the file, without `verify_audit()` noticing.

### Scoring: `behavior_scoring.py`

Parses `logs.txt` lines such as `[2026-12-22 10:00:00] [WARN] AUTH_FAILURE user=alice ip=203.0.113.7`
(unparseable lines and impossible dates are skipped). Per-user score from fixed
points per event type plus off-hours points (0-24 LOW, 25-49 MEDIUM, 50+ HIGH).
Sliding 5-minute detectors: `BRUTE_FORCE` (5+ failures against one user),
`PASSWORD_SPRAY` (failures against 5+ users from one IP), `CREDENTIAL_STUFFING`
(3+ failures from an IP followed by a success). No machine learning.

### Integrations (optional)

- **Explanations** (`ollama_explainer.py`, `/api/ai-investigate`): asks a local
  Ollama model (`SENTINEL_OLLAMA_URL`, `SENTINEL_OLLAMA_MODEL`), with a timeout and
  at most 3 LLM attempts per request; otherwise rule-based text. The status itself
  always comes from the verifier.
- **S3 backup** (`cloud_db_sync.py`, `/api/cloud-sync`): uploads sealed windows
  with SSE-S3, object keys contain the window hash, a window counts as synced only
  after S3 confirmed it. Without `SENTINEL_S3_BUCKET`, `boto3` and AWS credentials
  it reports `configured: false`; the 60 s background sync starts only when configured.
- **Push** (Firebase Cloud Messaging): device tokens in `fcm_tokens.json`;
  breach, risk and manual alerts need the operator role and each kind has its own
  dedup and rate-limit gate. Needs `SENTINEL_FIREBASE_CREDENTIALS` and
  `firebase-admin`.
- **`start_tunnel.py`**: Cloudflare quick tunnel for remote demos; refuses with
  debug on or without API keys and needs `--yes`.

### Frontend: `frontend/`

React 18 + TypeScript + Vite 5, Zustand store. On start it calls `/api/status`;
live mode shows only what the API reports and re-reads it after every action.
Demo data (a real v2 chain made by `frontend/scripts/generate_mock_chain.py`) is
used only when no backend answers at all. Sign-in checks a key with `/api/session` and keeps
it in `sessionStorage`. Panels: window grid and details, AI investigation, threat
detections, dual-custody approvals, audit trail, push alerts. Details in
[../frontend/README.md](../frontend/README.md).

## Trust boundaries

- Whoever can write the data folder can change every file in it. Only the
  on-chain anchors are out of their reach, so the verifier never lets a local
  file excuse an anchored window, and the contract can be pinned outside the
  folder (`SENTINEL_CONTRACT_ADDRESS`). `api_keys.json` (by default) and
  `audit_log.jsonl` are in the folder and are NOT protected against this
  writer: they could add admin keys or rewrite the audit trail.

- The on-chain anchor is the reference; the local seal alone is not trusted once a
  window is anchored.
- The anchorer key is trusted to submit the right hashes; the contract cannot
  check SHA-256 window hashes, and neither `num_lines` nor `previous_hash` is in
  the Merkle leaf (the window hash commits to `previous_hash`).
- A window can be rewritten without trace until it is anchored.
- The default chain is an in-memory Hardhat node; anchors disappear when it stops.

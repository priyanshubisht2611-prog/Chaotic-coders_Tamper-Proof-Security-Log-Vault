<!-- Header -->
<p align="center">
  <img src="https://capsule-render.vercel.app/api?type=waving&color=gradient&customColorList=6,11,20&height=200&section=header&text=Sentinel%20Vault&fontSize=55&fontAlignY=38&fontAlign=50&desc=Tamper-Evident%20Security%20Log%20Vault&descAlignY=58&descAlign=50&animation=fadeIn" width="100%" alt="Sentinel Vault banner" />
</p>

<p align="center">
  <img src="https://img.shields.io/badge/License-MIT-yellow.svg?style=for-the-badge" alt="MIT license" />
  <img src="https://img.shields.io/badge/Python-3.12-3776AB?style=for-the-badge&logo=python&logoColor=white" alt="Python 3.12" />
  <img src="https://img.shields.io/badge/Node.js-24.12%2B-339933?style=for-the-badge&logo=nodedotjs&logoColor=white" alt="Node.js 24.12+" />
  <img src="https://img.shields.io/badge/React-18-61DAFB?style=for-the-badge&logo=react&logoColor=black" alt="React 18" />
  <img src="https://img.shields.io/badge/Solidity-0.8.34-363636?style=for-the-badge&logo=solidity&logoColor=white" alt="Solidity 0.8.34" />
</p>

# Sentinel Vault

Sentinel Vault is a tamper-evident vault for security logs. It cuts a log file
into time windows, seals each window with a SHA-256 hash that also covers the
previous window's hash, and anchors those hashes on an Ethereum-compatible chain
(a local Hardhat node by default) in Merkle batches through the `LogVault`
contract. A verifier recomputes every window from the current log file and
compares it with the on-chain anchor, so editing a log line, rewriting a local
seal or deleting a window's record shows up as `TAMPERED` or `MISSING`. A Flask
API and a React dashboard show the result, and add API-key roles, dual-custody
approval for destructive actions, a hash-chained audit trail of operator actions
and rule-based detection of login attacks.

It detects tampering; it does not prevent it, and it does not encrypt the logs.

## How tamper detection works

1. **Windows.** `backend/log_generator.py` (or any writer using the same line
   format) appends lines to `logs.txt`. `backend/hash_windows.py` wakes up every
   `SENTINEL_WINDOW_SECONDS` (default 3600, on wall-clock boundaries) and seals all
   complete lines added since the last seal into one window.
2. **Hash chain (v2).** A window's hash is
   `sha256(canonical JSON of {"v": 2, "prev": <previous window hash>, "lines": [...]})`
   (`backend/vault_hash.py`). The JSON encoding makes line boundaries
   unambiguous, each line is hashed as its original bytes without the line
   ending, and the first window starts
   from an all-zero genesis hash (after a `reset_demo`, the first new window links
   to the last window hash of the archived run instead, so the chain continues).
   The record (id, line count, hashes, times) is appended to `hash_chain.json`.
3. **Merkle batch on LogVault.** After sealing, all windows that are not on chain
   yet are anchored as one batch: the contract receives the window hashes,
   recomputes the Merkle root itself (leaf = `keccak256(keccak256(abi.encode(windowId, windowHash)))`,
   OpenZeppelin `StandardMerkleTree` layout) and stores it. Batches must start at
   `nextWindowId`, so anchors are append-only, and only allow-listed anchorer
   accounts can anchor. Details: [blockchain/README.md](blockchain/README.md).
4. **Verification.** `verification_core.get_report()` (used by the API, the
   dashboard and `backend/verify.py`) recomputes every window from the current
   `logs.txt` and compares it with the on-chain anchor:

| Status | Meaning |
|---|---|
| `INTACT` | the recomputed hash equals the on-chain anchor |
| `TAMPERED` | the recomputed hash differs from the anchor (log lines changed), or the local seal differs from the anchor (`hash_chain.json` rewritten); `reason` says which |
| `MISSING` | the window is anchored on-chain, but its local record or its log lines are gone |
| `PENDING_ANCHOR` | the window matches its local seal but is not anchored yet, or the chain is offline |

Without a chain connection, windows are checked against their local seals only
and a match is reported as `PENDING_ANCHOR`, never `INTACT`.

## Features

- Window sealing with the v2 SHA-256 hash chain; only complete lines are sealed.
- `LogVault` contract (Solidity 0.8.34): Merkle batch anchoring, anchorer
  allow-list, two-step ownership transfer, per-window Merkle proofs, an event that
  carries every window hash so a verifier can name the changed window.
- One verifier for the API, the dashboard and the CLIs (`backend/verify.py`,
  `blockchain/verify_onchain.py`, which also needs the chain; exit code 1 when
  something is wrong). Windows are read at fixed positions in `logs.txt`, so a
  deleted or inserted line marks its window and every later one `TAMPERED`
  (only after a deleted window record, which is reported itself, are the next
  window's lines looked for behind the deleted window's lines).
- Flask API ([docs/API.md](docs/API.md)) with API keys stored as SHA-256 hashes,
  sent only in the `X-API-Key` header, and three roles (`viewer < operator < admin`).
- Dual custody: `reset_demo`, `purge_archive` and `rotate_keys` run only after a
  different admin approves the request; approvals expire (default 15 minutes).
  `reset_demo` moves the data to `archive/<timestamp>/`; evidence is never deleted
  by a reset. `purge_archive` deletes old archive folders, but keeps any whose
  windows are not all anchored yet; anchored windows of a purged folder are
  reported `MISSING` from then on (deleting anchored evidence is never silent).
- Hash-chained audit trail of API actions (`/api/audit`, `/api/audit/verify`).
- Rule-based user risk scores and sliding-window detection of brute force,
  password spray and credential stuffing (`/api/user-scores`).
- Plain-language explanations per window (`/api/ai-investigate`): a local
  [Ollama](https://ollama.com) model if one is running, otherwise rule-based text.
  The explanation never decides the status.
- React dashboard: window grid and details, sign-in with an API key, simulate
  attack (demo mode), approvals, audit trail, threat detections, unsigned JSON
  export, optional Firebase push alerts. It falls back to labelled demo data only
  when no backend answers. See [frontend/README.md](frontend/README.md).
- Optional integrations that report `configured: false` instead of pretending:
  S3 backup of sealed windows (`/api/cloud-sync`, needs `boto3`, a bucket and AWS
  credentials) and Firebase push (needs a service account).

## Architecture

```mermaid
flowchart LR
    gen["log_generator.py"] -->|append lines| logs[("logs.txt")]
    logs --> sealer["hash_windows.py<br/>seal window (v2 SHA-256 chain)"]
    sealer --> chainfile[("hash_chain.json")]
    sealer -->|"anchor_pending: one Merkle batch"| vault["LogVault.sol<br/>(Hardhat node :8545)"]
    logs --> verifier["verification_core.get_report()"]
    chainfile --> verifier
    vault -->|"roots + BatchAnchored events"| verifier
    verifier --> api["dashboard_app.py<br/>Flask API :5000"]
    verifier --> cli["verify.py / verify_onchain.py"]
    api --> custody["dual_custody.py"]
    api --> audit[("audit_log.jsonl<br/>hash-chained")]
    api --> scoring["behavior_scoring.py"]
    api -. optional .-> ollama["Ollama"]
    api -. optional .-> s3["S3"]
    api -. optional .-> fcm["Firebase push"]
    ui["React dashboard<br/>Vite :3000"] -->|"/api proxy, X-API-Key"| api
```

All runtime state lives in one git-ignored folder, `data/` by default
(`SENTINEL_DATA_DIR`). More detail: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

## Quickstart

Requirements: Git, Python 3.10 or newer (3.12 is what CI and the test runs below
use) and Node.js 24.12 or newer with npm (the frontend's firebase SDK requires it).
On Windows use **Git Bash** (it comes with Git for Windows) for the scripts.

### Windows (Git Bash)

```bash
git clone https://github.com/priyanshubisht2611-prog/Chaotic-coders_Tamper-Proof-Security-Log-Vault.git
cd Chaotic-coders_Tamper-Proof-Security-Log-Vault
bash scripts/setup.sh          # backend/.venv, Python and npm dependencies, compiles LogVault

# two admin keys for the dual-custody demo; each key is printed once, save them
backend/.venv/Scripts/python.exe backend/manage_keys.py add alice admin
backend/.venv/Scripts/python.exe backend/manage_keys.py add bob admin

bash scripts/dev.sh            # starts everything; Ctrl+C stops everything
```

PowerShell users can start the stack with
`powershell -ExecutionPolicy Bypass -File scripts\dev.ps1` after running
`setup.sh` once in Git Bash.

### macOS / Linux

```bash
git clone https://github.com/priyanshubisht2611-prog/Chaotic-coders_Tamper-Proof-Security-Log-Vault.git
cd Chaotic-coders_Tamper-Proof-Security-Log-Vault
bash scripts/setup.sh

backend/.venv/bin/python backend/manage_keys.py add alice admin
backend/.venv/bin/python backend/manage_keys.py add bob admin

bash scripts/dev.sh
```

`setup.sh` and `dev.sh` were run from a clean clone in Git Bash on Windows 11;
they avoid bash 4 features so the macOS system bash can run them, but they have
not been run on macOS or Linux yet. On macOS, port 5000 may be taken by the
AirPlay Receiver; turn it off or the API cannot start.

### What `dev.sh` starts

| Service | Address | Log |
|---|---|---|
| Hardhat node (reused if one already answers) | http://127.0.0.1:8545 | `data/logs/hardhat-node.log` |
| `blockchain/deploy.py` (only if there is no working deployment) | | `data/logs/deploy.log` |
| `backend/log_generator.py` | | `data/logs/log-generator.log` |
| `backend/hash_windows.py` (seal + anchor every 30 s) | | `data/logs/hash-windows.log` |
| `backend/dashboard_app.py` (demo mode) | http://127.0.0.1:5000 | `data/logs/api.log` |
| Vite dev server (`/api` proxied to Flask), on 127.0.0.1 only | http://127.0.0.1:3000 | `data/logs/frontend.log` |

`dev.sh` sets `SENTINEL_DEMO_MODE=1`, `SENTINEL_WINDOW_SECONDS=30` (unless you
exported another value), keeps the vault in `data/dev/` and reads API keys from
`data/api_keys.json`, the file `manage_keys.py` writes by default. A Hardhat node
keeps its chain in memory, so whenever `dev.sh` starts a new node it moves the
previous `data/dev/` to `data/dev-previous/<timestamp>/` and starts a fresh vault.

To start the pieces by hand instead, use one terminal each, from the repo root,
with the venv activated (`source backend/.venv/bin/activate`, or
`source backend/.venv/Scripts/activate` in Git Bash):

```bash
cd blockchain && npx hardhat node                      # terminal 1
python blockchain/deploy.py                            # once per new node
python backend/log_generator.py                        # terminal 2
SENTINEL_WINDOW_SECONDS=30 python backend/hash_windows.py
SENTINEL_WINDOW_SECONDS=30 SENTINEL_DEMO_MODE=1 python backend/dashboard_app.py
cd frontend && npm run dev                             # http://127.0.0.1:3000
```

Vite listens on 127.0.0.1 only (`server.host` in `frontend/vite.config.ts`),
because it proxies `/api` to Flask. `npm run dev -- --host` opts in to listening
on all network interfaces; other machines on your network can then reach the
dashboard and every `/api` route on port 3000, so do that only deliberately.

Without `dev.sh` the vault is in `data/`. `cd frontend && npm run build` makes
`frontend/dist/`, which the Flask server also serves at http://127.0.0.1:5000/.

## Demo walkthrough

With `bash scripts/dev.sh` running and the two admin keys created:

1. Open http://127.0.0.1:3000 and click **Open Dashboard**. Within 30 s the first
   window is sealed and anchored; click **Verify Logs** to re-read the status. The
   chips show **Live backend** and **Chain 31337**; windows turn `INTACT`.
2. Click **Sign in** and paste alice's key. The bar shows `alice · admin`.
3. **Tamper with a log line:** click **Simulate Attack** and confirm. The server
   changes one line of a window (`POST /api/simulate-attack`); that window becomes
   `TAMPERED` with the reason "Log lines changed since anchoring", the others stay
   `INTACT`. The same check from the command line (exit code 1 while anything is
   `TAMPERED` or `MISSING`, 2 when a contract is configured but the chain cannot
   be reached):

   ```bash
   SENTINEL_DATA_DIR=data/dev backend/.venv/Scripts/python.exe backend/verify.py   # bin/python on macOS/Linux
   ```
4. **Rewrite the local seal or delete a record (optional, by hand):** editing a
   window's lines in `data/dev/logs.txt` *and* its `window_hash` in
   `data/dev/hash_chain.json` still gives `TAMPERED`, because the anchor on chain
   differs. Removing an anchored window's record from `hash_chain.json` gives
   `MISSING`.
5. **Login attacks:** append failed logins for one user, then open **Threat
   detections** (signed in). Eight lines like these produced a `BRUTE_FORCE`
   alert for user `admin` from `203.0.113.7` in today's run:

   ```bash
   for i in 1 2 3 4 5 6 7 8; do
     echo "[$(date '+%Y-%m-%d %H:%M:%S')] [WARN] AUTH_FAILURE user=admin ip=203.0.113.7" >> data/dev/logs.txt
   done
   ```
6. **Dual-custody reset:** signed in as alice, click **Request Reset** and confirm.
   The request appears under **Dual custody approvals**; the server refuses to let
   alice approve her own request (HTTP 409). Sign out, sign in with bob's key and click
   **Approve & run**. The vault files move to `data/dev/archive/<timestamp>/`.
   Archived windows that are still `INTACT` leave the list; the window you
   tampered with in step 3 stays `TAMPERED` (reason "Archived in …"), because a
   reset must never hide tampering that the chain can prove. The next windows
   continue the window ids and the hash chain of the archived run, so they are
   anchored as the next batch on the same contract and turn `INTACT`. For a demo
   with an empty list, start over with a new Hardhat node and data folder.
7. **Audit trail:** the **Audit trail** panel lists the actions above and whether
   the trail's own hash chain is intact (`GET /api/audit/verify`).

The same flows work over plain HTTP, for example
`curl -H "X-API-Key: <key>" http://127.0.0.1:5000/api/session`; see
[docs/API.md](docs/API.md). `backend/live_demo.py` runs a scripted variant in the
terminal; it archives the current vault first, so point it at a scratch folder:
`SENTINEL_DATA_DIR=/tmp/sv-demo python backend/live_demo.py`.

## Configuration

Everything is read from environment variables by `backend/config.py`; nothing
loads a `.env` file automatically. Every variable, its default and its purpose is
listed in [backend/.env.example](backend/.env.example). The ones you are most
likely to change:

| Variable | Default | Purpose |
|---|---|---|
| `SENTINEL_DATA_DIR` | `<repo>/data` | all runtime state (`dev.sh` uses `data/dev`) |
| `SENTINEL_WINDOW_SECONDS` | `3600` | window length (`dev.sh` uses 30) |
| `SENTINEL_DEMO_MODE` | `0` | `1` enables `POST /api/simulate-attack` |
| `SENTINEL_RPC_URL` / `SENTINEL_CHAIN_ID` | `http://127.0.0.1:8545` / unset | chain endpoint and expected chain id |
| `SENTINEL_ANCHOR_PRIVATE_KEY` | unset | anchoring key; unset = first account of a local dev node |
| `SENTINEL_CONTRACT_ADDRESS` | unset | pins the LogVault address outside the data folder (recommended for any vault you rely on) |
| `SENTINEL_API_KEYS_FILE` | `<data>/api_keys.json` | hashed API keys (`manage_keys.py add/list/rotate/remove`) |
| `SENTINEL_HOST` / `SENTINEL_PORT` | `127.0.0.1` / `5000` | API address |

Chain-only settings: [blockchain/.env.example](blockchain/.env.example). Firebase
settings for the dashboard: [frontend/.env.example](frontend/.env.example).

## Testing

Results of the runs on 2026-12-22 (Windows 11, Python 3.12, Node 26.15); details in
[docs/TEST_REPORT.md](docs/TEST_REPORT.md). CI ([.github/workflows/ci.yml](.github/workflows/ci.yml))
is set up to run the same backend, contract and frontend commands on Ubuntu with
Python 3.12 and Node 24 (it has not run on GitHub yet).

```bash
# backend (from the repo root; use backend/.venv/bin/python on macOS/Linux)
backend/.venv/Scripts/python.exe -m pytest backend/tests -q
#   318 passed, 14 skipped  (the 14 need a running Hardhat node)

# chain and integration tests against a node: start `cd blockchain && npx hardhat node` first
backend/.venv/Scripts/python.exe -m pytest backend/tests -q -k "integration or chain"
#   137 passed

# contracts
cd blockchain && npx hardhat test          # 14 passing (includes Merkle vectors shared with the Python tests)

# frontend
cd frontend && npm run build && npm run lint && npx vitest run
#   build ok (one chunk-size warning), lint clean, 23 files / 135 tests passed
```

## Security model and known limitations

- **The data folder is a trust boundary.** Everything in `data/` (or
  `SENTINEL_DATA_DIR`) can be changed by whoever can write that folder, and
  only the on-chain anchors protect against them. So:
  `deployment.json` can be deleted or repointed: pin the contract with
  `SENTINEL_CONTRACT_ADDRESS` outside the folder (then `verify.py` exits 2 if
  the pinned contract cannot be checked). `archived_runs.json` cannot hide
  anything: an archived window is left out only while its archived evidence
  still matches its anchor. `api_keys.json` is there **by default**
  (`SENTINEL_API_KEYS_FILE`): someone who can write it can add two admin keys
  and approve any dual-custody action (`reset_demo`, `purge_archive`,
  `rotate_keys`), so roles and dual custody do not protect against them. Keep
  the key file outside the data folder, readable only by the service account,
  for anything beyond a demo. The audit trail is in the folder too (next item).

- **Trust in the anchorer key.** The contract cannot check SHA-256 window hashes;
  it stores whatever an allow-listed anchorer sends. Whoever holds that key can
  anchor a wrong or unlinked sequence. A window is protected only after it is
  anchored: until then (up to one window length plus the anchoring step) its log
  lines and seal can be rewritten locally without trace.
- **Local Hardhat by default.** Without `SENTINEL_ANCHOR_PRIVATE_KEY` the first
  unlocked account of a local dev node (chain id 31337/1337) signs. A Hardhat node
  keeps its chain in memory: stopping it loses every anchor. Using a public
  network (RPC URL, chain id, funded anchorer key) is supported by the
  configuration but was not exercised in today's runs.
- **The audit trail is not tamper-proof.** Its hash chain uses plain SHA-256
  without a secret key, and its latest `entry_hash` is not stored anywhere else.
  It detects accidental or careless edits (a changed, inserted or deleted entry
  whose hashes were not recomputed), but anyone who can write `audit_log.jsonl`
  can change an entry (for example who approved a dual-custody action) and
  recompute every later hash, or truncate or rewrite the file, and
  `/api/audit/verify` still reports it intact. Making it tamper-evident would
  need an HMAC key kept outside the data folder or anchoring its latest hash.
- **Demo-mode endpoints.** `SENTINEL_DEMO_MODE=1` lets any operator change log
  lines through `/api/simulate-attack`. Keep it off outside demos (default off;
  the route then answers 404).
- **Public status.** `/api/status`, `/api/health` and `/api/llm-status` need no
  key: anyone who can reach the API sees window statuses, hashes and reasons. The
  API listens on 127.0.0.1 with the Flask development server; it is not set up for
  production hosting. The Vite dev server proxies `/api` to Flask, so whoever can
  reach port 3000 can reach the API too. Vite listens on 127.0.0.1 by default
  (`frontend/vite.config.ts`, also under `dev.sh`/`dev.ps1`); `npm run dev -- --host`
  opts in to all interfaces, which exposes the dashboard and every `/api` route to
  your network. `backend/start_tunnel.py` can publish
  the API through a Cloudflare quick tunnel (refuses without API keys or with debug on, needs `--yes`).
- **Resets and anchoring.** The contract's window sequence is append-only and
  contiguous, so a `reset_demo` does not restart it: new windows continue the
  ids, and the first one links to the archived run's last window hash (recorded
  as `last_window_hash` in `archived_runs.json`; it is the anchored
  `lastWindowHash` when that run was anchored). Windows of the archived run that
  were never anchored are anchored first, from their archive folder, in the same
  batch as the new ones. A vault reset by a version before this fix (2026-12-22;
  its `archived_runs.json` entries have no `last_window_hash`) started the new run
  from the genesis hash; that run cannot be anchored on the same contract, so
  start such a demo over on a new chain and data folder. A reset never hides
  anything the chain can prove: anchored windows of an archived run are verified
  from the archive folder, and any that is not `INTACT` there keeps being
  reported.
- **Windows are defined by sealing time,** not by the timestamps inside the log
  lines.
- **The JSON export is unsigned**; it is a snapshot of the dashboard, not proof.
- **Large files in git.** `frontend/public/videos/` holds about 8.8 MB of video
  and poster images (`hero.mp4` 3.4 MB, `villain.mp4` 5.2 MB) in the history;
  Git LFS or an external host would keep clones smaller.
- **Dependency advisories.** On 2026-12-22 `npm ci` reported 6 high-severity
  advisories in `blockchain/` (development tooling, see
  [blockchain/README.md](blockchain/README.md)) and 8 (3 moderate, 2 high,
  3 critical) in `frontend/`; they have not been triaged yet.

## Project structure

```
.
├── backend/                 Flask API, sealer, verifier, auth, dual custody, scoring
│   ├── config.py            every path and setting (environment variables)
│   ├── vault_hash.py        the window hash (v2; v1 for legacy chains)
│   ├── hash_windows.py      seals windows and anchors them
│   ├── verification_core.py the verifier behind /api/status and verify.py
│   ├── chain_client.py      LogVault client: Merkle tree, anchoring, checks
│   ├── dashboard_app.py     Flask API (docs/API.md), serves frontend/dist
│   ├── api_auth.py, manage_keys.py     API keys and roles
│   ├── dual_custody.py, audit_trail.py two-admin approvals, hash-chained audit log
│   ├── behavior_scoring.py  risk scores and login-attack detection
│   ├── live_demo.py         tamper_window, archive_and_reset, scripted demo
│   ├── log_generator.py, verify.py, state_io.py
│   ├── ollama_explainer.py, cloud_db_sync.py, start_tunnel.py   optional extras
│   ├── requirements*.txt, .env.example
│   └── tests/               pytest suite
├── blockchain/              LogVault.sol, Hardhat tests, deploy/anchor/verify scripts
├── frontend/                React + Vite dashboard (see frontend/README.md)
├── docs/                    API.md, ARCHITECTURE.md, TEST_REPORT.md
├── scripts/                 setup.sh, dev.sh, dev.ps1
├── .github/workflows/ci.yml
└── data/                    runtime state (git-ignored, created on first run)
```

## Team

Built by **Chaotic Coders** (Priyanshu Bisht and contributors) as a hackathon
project for problem statement PS 9.

## License

MIT, see [LICENSE](LICENSE).

<!-- Footer -->
<p align="center">
  <img src="https://capsule-render.vercel.app/api?type=waving&color=gradient&customColorList=6,11,20&height=120&section=footer" width="100%" alt="Footer" />
</p>

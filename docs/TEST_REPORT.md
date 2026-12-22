# Sentinel Vault test report

Date: 2026-12-22. Branch `complete-sentinel-vault`. Machine: Windows 11, Python
3.12.10, Node 26.15 / npm 11.21 (the frontend requires Node 24.12 or newer).
Every number below was observed in these runs; nothing is extrapolated.

## Automated tests

| Suite | Command | Result |
|---|---|---|
| Backend, no chain | `python -m pytest backend/tests -q` | 309 passed, 10 skipped (the 10 need a Hardhat node) |
| Backend chain + integration, node running | `python -m pytest backend/tests -q -k "integration or chain"` | 136 passed |
| Backend, node running | `python -m pytest backend/tests -q` | 319 passed |
| Contracts | `cd blockchain && npm ci && npx hardhat test` | 14 passing (includes the Merkle vectors shared with the Python tests) |
| Frontend build | `cd frontend && npm ci && npm run build` | ok, one warning: a chunk larger than 500 kB |
| Frontend lint | `npm run lint` | clean (zero warnings allowed) |
| Frontend unit/component | `npx vitest run` | 21 files, 124 tests passed |

The Python environment was a fresh venv with
`pip install -r backend/requirements.txt -r backend/requirements-dev.txt -r blockchain/requirements.txt`.
The suites were run again from a clean clone after `bash scripts/setup.sh`, with
the same counts; the "node running" rows used a standalone `npx hardhat node` on
port 8545 with no other process sending transactions.

## End-to-end scenario (local Hardhat node)

Settings: `SENTINEL_WINDOW_SECONDS=1`, `SENTINEL_DEMO_MODE=1`, API keys for
`alice` (admin), `bob` (admin) and an operator.

| Step | Observed outcome |
|---|---|
| `blockchain/deploy.py` | LogVault deployed, gas 1,044,741 |
| `log_generator.py` + `hash_windows.py --once` | 4 windows sealed |
| `blockchain/anchor_to_chain.py` | windows 0..3 anchored as batch 0 |
| `backend/verify.py` | 4 INTACT, exit code 0 |
| `GET /api/status` | 4 INTACT, chain connected |
| No key / wrong key / key in the query string | 401 / 401 / 401 |
| Operator calls `POST /api/actions/approve` | 403 |
| CORS preflight (`OPTIONS`) | 200 |
| `GET /api/session` with alice's key | principal `alice`, role `admin` |
| `POST /api/simulate-attack` on window 1 | window 1 TAMPERED ("Log lines changed since anchoring"), others INTACT |
| Edit window 2's log lines and rewrite its local seal | window 2 TAMPERED |
| Delete window 3's record from `hash_chain.json` | window 3 MISSING |
| alice requests `reset_demo`; alice approves | 409 (self-approval refused) |
| bob approves | APPROVED; data moved to `data/archive/<timestamp>/`; status then empty |
| `GET /api/audit/verify` | intact, 4 entries |
| Edit one word in `audit_log.jsonl`, verify again | `intact: false`, `first_bad_seq: 3` |
| Append 8 `AUTH_FAILURE user=admin ip=203.0.113.7` lines, `GET /api/user-scores` | `BRUTE_FORCE` alert: user `admin`, IP `203.0.113.7`, count 8 |
| `POST /api/cloud-sync` without S3 settings | `success: false`, `configured: false` |
| API log | no errors |

## Dev scripts

`scripts/setup.sh` ran to completion from a clean clone in Git Bash (about
1.5 minutes with warm package caches). `scripts/dev.sh` started the Hardhat node,
deployed LogVault, started the log generator, sealer, API and Vite; windows were
sealed and anchored every 30 s; the dashboard answered on port 3000 and showed
"Live backend" and "Chain 31337". Through the Vite proxy: simulate-attack turned window 1 TAMPERED,
self-approval of `reset_demo` gave 409, a second admin's approval archived the
vault, and the audit trail verified as intact. Ctrl+C (SIGINT) stopped every
process. `scripts/dev.ps1 -StopAfterSeconds 45` (Windows PowerShell 5.1)
started the same services, sealed and anchored windows 0 and 1, and stopped
everything at the end. The scripts have not been run
on macOS or Linux.

## Issue found

After an approved `reset_demo` on the same contract, the next windows (ids 3 and
4 in the run above) stayed `PENDING_ANCHOR`: `hash_windows.py` logged "Refusing to
anchor: window 3 does not link to the previous window hash". The fresh vault's
first window starts from the genesis hash, while `anchor_pending` requires it to
link to the last anchored hash. This needs a backend fix; until then, restart the
demo stack (new chain) after a reset.

## Not covered

- CI has not run on GitHub yet.
- Public test networks, S3 with real credentials, Firebase push and Ollama were
  not exercised.
- No load or performance testing.

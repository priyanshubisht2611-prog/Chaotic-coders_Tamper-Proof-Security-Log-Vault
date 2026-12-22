# Sentinel Vault test report

Date: 2026-12-22. Branch `complete-sentinel-vault`. Machine: Windows 11, Python
3.12.10, Node 26.15 / npm 11.21 (the frontend requires Node 24.12 or newer).
Every number below was observed in these runs; nothing is extrapolated.

## Automated tests

| Suite | Command | Result |
|---|---|---|
| Backend, no chain | `python -m pytest backend/tests -q` | 318 passed, 14 skipped (the 14 need a Hardhat node) |
| Backend chain + integration, node running | `python -m pytest backend/tests -q -k "integration or chain"` | 137 passed |
| Backend, node running | `python -m pytest backend/tests -q` | 332 passed |
| Contracts | `cd blockchain && npm ci && npx hardhat test` | 14 passing (includes the Merkle vectors shared with the Python tests) |
| Frontend build | `cd frontend && npm ci && npm run build` | ok, one warning: a chunk larger than 500 kB |
| Frontend lint | `npm run lint` | clean (zero warnings allowed) |
| Frontend unit/component | `npx vitest run` | 23 files, 135 tests passed |

The Python environment was a fresh venv with
`pip install -r backend/requirements.txt -r backend/requirements-dev.txt -r blockchain/requirements.txt`.
The suites were run again from a clean clone after `bash scripts/setup.sh`, with
the same counts; the "node running" rows used a standalone `npx hardhat node` on
port 8545 with no other process sending transactions. The counts above were
updated on 2026-12-22 after the review fixes described at the end of this file
(re-run with the existing venv and `node_modules`; the "node running" rows on a
Hardhat node on port 8741, "no chain" with `SENTINEL_RPC_URL` pointing at an
unused port).

## End-to-end scenario (local Hardhat node)

Settings: `SENTINEL_WINDOW_SECONDS=1`, `SENTINEL_DEMO_MODE=1`, API keys for
`alice` (admin), `bob` (admin) and an operator.

| Step | Observed outcome |
|---|---|
| `blockchain/deploy.py` | LogVault deployed, gas 1,044,741 |
| 4 rounds of `log_generator.py --count 3 --delay 0 0` + `hash_windows.py --once --no-anchor` | windows 0..3 sealed (one per round) |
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
| bob approves | APPROVED; data moved to `data/archive/<timestamp>/`; status then empty (observed before the review fixes below; archived windows that are not `INTACT` now stay in the status) |
| `GET /api/audit/verify` | intact, 4 entries |
| Edit one word in `audit_log.jsonl`, verify again | `intact: false`, `first_bad_seq: 3` |
| Append 8 `AUTH_FAILURE user=admin ip=203.0.113.7` lines, `GET /api/user-scores` | `BRUTE_FORCE` alert: user `admin`, IP `203.0.113.7`, count 8 |
| `POST /api/cloud-sync` without S3 settings | `success: false`, `configured: false` |
| API log | no errors |

The sealing and anchoring rows were re-run on 2026-12-22 on a separate Hardhat
node and data folder to record the exact commands: deploy (gas 1,044,741), four
rounds sealing windows 0..3, `anchor_to_chain.py` anchoring them as batch 0, and
`verify.py` reporting 4 INTACT with exit code 0. `hash_windows.py --once` without
`--no-anchor` anchors right away (window 4 went into batch 1 on its own). With an
unreachable RPC URL, `deploy.py` exits 1 and `anchor_to_chain.py` exits 2.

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

After the scripts were changed to start Vite with `--host 127.0.0.1` (re-run on
2026-12-22): `dev.sh` started all six services, Vite listened on 127.0.0.1:3000
only, `/api/health` through the proxy answered 200 on 127.0.0.1 and localhost, a
request to the machine's LAN address on port 3000 got no connection, and windows
0 and 1 were sealed and anchored as batches 0 and 1. SIGTERM to `dev.sh` stopped
every service and freed ports 8545, 5000 and 3000. `dev.ps1 -StopAfterSeconds 40`
exited 0, with Vite on 127.0.0.1:3000, and left no process behind.

Later on 2026-12-22 the default itself was changed: `frontend/vite.config.ts` now
sets `server.host` to `127.0.0.1`, and `dev.sh`/`dev.ps1` run a plain `npm run dev`.
A plain `npm run dev` then listened on `127.0.0.1:3000` only (netstat), answered
200 there and refused a connection on the machine's LAN address; `npm run dev --
--host` listened on `0.0.0.0:3000` and `[::]:3000`. `tooling/viteConfig.test.ts`
checks the default.

## Issue found and fixed: anchoring after `reset_demo`

After an approved `reset_demo` on the same contract, the next windows (ids 3 and
4 in the run above) stayed `PENDING_ANCHOR`: `hash_windows.py` logged "Refusing to
anchor: window 3 does not link to the previous window hash". The fresh vault's
first window started from the genesis hash, while `anchor_pending` requires it to
link to the last anchored hash.

Fix: `archive_and_reset()` records the archived run's last window hash
(`last_window_hash` in `archived_runs.json`; the on-chain `lastWindowHash` when the
run was fully anchored), the sealer uses it as `previous_hash` of the first new
window, the offline verifier expects exactly that link (a never-reset vault still
starts from genesis), and anchoring first includes archived windows that were never
anchored. Re-checked on 2026-12-22 on a Hardhat node on port 8731 with a temporary
data folder:

- `deploy.py`; two rounds of appending a line and `hash_windows.py --once`
  (windows 0 and 1 anchored as batches 0 and 1); `archive_and_reset()`; two rounds
  with `--no-anchor` (windows 2 and 3, window 2's `previous_hash` = window 1's hash);
  `anchor_to_chain.py` anchored windows 2..3 as batch 2; `verify.py` reported
  2 INTACT, exit code 0.
- `backend/tests/test_chain_reset_integration.py` (real node): the same flow through
  `hash_windows.anchor_new_windows()` (windows 2..3 as batch 1, status 2 INTACT),
  and an archived run that was never anchored: `anchor_to_chain.py` anchored windows
  0..3 as one batch, status 2 INTACT, and a further reset continued with window 4
  as the next batch. Both tests fail on the code before the fix.

## Review fixes (later on 2026-12-22)

Re-checked with a script on a Hardhat node on port 8741 and a temporary data
folder (`backend/` and `blockchain/` CLIs as separate processes):

- A line containing a lone `\r` and a line with the byte `0xE9` were sealed and
  anchored; `anchor_to_chain.py` and `verify_onchain.py` exited 0 and reported
  3 INTACT (before: refused / MISMATCH / `UnicodeDecodeError`).
- After `archive_and_reset()` and one new anchored window, `verify.py` and
  `verify_onchain.py` both reported "Total 1: 1 intact" and exited 0 (before,
  `verify_onchain.py` called every archived window deleted and exited 1).
- After deleting the newest anchored record (window 3) and sealing again, the
  new window got id 4 and was anchored as the next batch: window 3 MISSING,
  window 4 INTACT (before: id 3 reused, TAMPERED, anchoring refused forever).
- `hash_chain.json` and `logs.txt` emptied plus a forged `archived_runs.json`
  entry (non-existent folder, `known_problems` MISSING): windows 3 and 4 still
  MISSING ("archive folder is gone").
- `deployment.json` deleted: without `SENTINEL_CONTRACT_ADDRESS` the vault looks
  not deployed (documented limitation); with the pin, `verify.py` connected to
  the contract and reported both deleted windows MISSING.

The other fixes (RPC URL redaction in `/api/status`, contract pin refusing a
repointed `deployment.json`, reset refused while the chain is unavailable,
`purge_archive` keeping unanchored archives, window time range) are covered by
new tests in `backend/tests` and `frontend/src`.

## Not covered

- CI has not run on GitHub yet.
- Public test networks, S3 with real credentials, Firebase push and Ollama were
  not exercised.
- No load or performance testing.

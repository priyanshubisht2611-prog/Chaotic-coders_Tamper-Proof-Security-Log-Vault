# Sentinel Vault API and module contract

This file is the agreement between the backend, frontend, blockchain and core
modules. Change it only together with every side that depends on it.

## Authentication and roles

- Send the key in the `X-API-Key` header. Keys in the query string are rejected.
- Keys live in `SENTINEL_API_KEYS_FILE` (default `data/api_keys.json`; whoever can
  write the data folder can then add keys, so keep it elsewhere outside demos), stored as
  SHA-256 hashes, never in source code or in the frontend bundle:

  ```json
  {"principals": [
    {"name": "alice", "role": "admin",    "key_sha256": "<hex>"},
    {"name": "bob",   "role": "operator", "key_sha256": "<hex>"}
  ]}
  ```
  `python backend/manage_keys.py add <name> <role>` creates a principal and prints
  its key once.
- Roles are ordered `viewer < operator < admin`. A route that needs `operator`
  also accepts `admin`.
- Errors: `401 {"success": false, "error": "..."}` for a missing/unknown key,
  `403` when the role is too low. CORS preflight (`OPTIONS`) never needs a key.

| Route | Method | Role |
|---|---|---|
| `/api/health` | GET | public |
| `/api/status` | GET | public |
| `/api/llm-status` | GET | public |
| `/api/session` | GET | viewer |
| `/api/user-scores` | GET | viewer |
| `/api/audit` | GET | viewer |
| `/api/audit/verify` | GET | viewer |
| `/api/actions/pending` | GET | viewer |
| `/api/ai-investigate` | GET | viewer |
| `/api/fcm-status` | GET | viewer |
| `/api/actions/request` | POST | operator |
| `/api/cloud-sync` | POST | operator |
| `/api/register-fcm-token` | POST | operator |
| `/api/send-alert` | POST | operator |
| `/api/breach-alert` | POST | operator |
| `/api/risk-alerts` | POST | operator |
| `/api/simulate-attack` | POST | operator, and only when `SENTINEL_DEMO_MODE=1` (else 404) |
| `/api/actions/approve` | POST | admin |
| `/api/actions/reject` | POST | admin |

## Responses

Every JSON response has `"success": true|false`; failures add `"error": "<message>"`.

### GET /api/health
`{"success": true, "version": "<string>"}`

### GET /api/session
`{"success": true, "principal": "alice", "role": "admin"}`

### GET /api/status
```json
{
  "success": true,
  "generated_at": "2026-12-22T10:00:00Z",
  "window_seconds": 3600,
  "chain": {"connected": true, "chain_id": 31337, "address": "0x…", "reason": null},
  "summary": {"total": 4, "intact": 2, "tampered": 1, "missing": 0, "pending_anchor": 1},
  "windows": [
    {
      "window_id": 0,
      "status": "INTACT",
      "reason": "Matches the on-chain anchor",
      "timestamp": "2026-12-22T10:00:00Z",
      "window_start": "2026-12-22T09:00:00Z",
      "window_end": "2026-12-22T10:00:00Z",
      "num_lines": 16,
      "hash_version": 2,
      "sealed_hash": "<hex from hash_chain.json, or null if MISSING>",
      "recomputed_hash": "<hex from current logs, or null if MISSING>",
      "anchored_hash": "<hex on-chain, or null>",
      "anchored": true,
      "batch_id": 0
    }
  ]
}
```
Window times: `timestamp` is when the window was **sealed**, i.e. the END of the
window, not its start. Its log lines were appended between `window_start` (the
previous seal; `null` for the first window of a vault and for records written before
this field existed) and `window_end` (= `timestamp`). All three are `null` for a
`MISSING` window whose record is gone.

Window `status` values:

| status | meaning |
|---|---|
| `INTACT` | recomputed hash equals the on-chain anchor (never reported for a window that is not anchored) |
| `TAMPERED` | recomputed hash differs from the on-chain anchor, or (not anchored) from the local seal, or the local seal differs from the anchor, or the record does not fit the chain (`reason` says which) |
| `MISSING` | anchored on-chain, but its local record or log lines are gone |
| `PENDING_ANCHOR` | matches its local seal, but is not anchored on-chain yet (or the chain is offline) |

When the chain is offline, `chain.connected` is false, `chain.reason` explains why,
and windows are checked against local seals only (`TAMPERED` / `PENDING_ANCHOR`
with `anchored: false`; never `INTACT`, and a deleted anchored window cannot be
seen). If a contract is configured (`SENTINEL_CONTRACT_ADDRESS` or
`deployment.json`), `chain.reason` then starts with
`Contract configured but unavailable, anchors NOT checked:`, which is an error,
not a normal local-only vault. The response is still 200.

### POST /api/simulate-attack  (demo mode only)
Body `{"window_id": 3}` (optional; default: the newest `INTACT` window, else the newest
`PENDING_ANCHOR` one, e.g. while the chain is offline).
Changes one log line inside that window. It never deletes files.
`{"success": true, "window_id": 3, "line_index": 2}`. `409` if no window can be tampered
(none is `INTACT` or `PENDING_ANCHOR`, or the chosen window has no record or lines left).

### Dual custody: /api/actions/*
- `POST /api/actions/request` body `{"action": "reset_demo" | "purge_archive" | "rotate_keys", "details": {...}}`.
  The requester is the authenticated principal (never taken from the body).
  `{"success": true, "approval": Approval}`
- `GET /api/actions/pending` → `{"success": true, "pending": [Approval, ...]}` (expired ones excluded)
- `POST /api/actions/approve` body `{"approval_id": "..."}`. The approver must be an
  admin who is NOT the requester. The approved action is executed immediately.
  `{"success": true, "approval": Approval, "result": {...}}`.
  `409` if expired, already decided, or self-approval.
- `POST /api/actions/reject` body `{"approval_id": "...", "reason": "..."}`.

`Approval = {"approval_id", "action", "details", "requested_by", "requested_at",
"expires_at", "status": "PENDING"|"APPROVED"|"REJECTED"|"EXPIRED", "decided_by", "decided_at"}`

`purge_archive` (details `{"older_than_days": N}`, default 30, N >= 1) deletes archive
folders older than N days. Result: `{"purged": [folder, ...], "kept_unanchored": [folder, ...],
"older_than_days": N}`; a folder whose windows are not all anchored yet is kept. Anchored
windows of a purged folder are reported `MISSING` from then on; that is deliberate.

`reset_demo` moves the vault files (logs, chain, state and any other runtime file) into
`data/archive/<timestamp>/` and starts fresh; the API keys, audit trail, approvals, push
tokens, `deployment.json`, `archived_runs.json` and `archive/` itself stay. It is refused
(the result has an `error`) while a configured chain is unreachable. Evidence is never deleted. Window ids and the hash chain continue across the reset (the
first new window links to the archived run's last window hash), so new windows are
anchored as the next batch on the same contract. Anchored windows of the archived run
are still verified from the archive folder: `INTACT` ones leave `/api/status`, any other
(e.g. a window tampered with before the reset) stays in it with a reason starting
"Archived in".

### GET /api/audit?limit=N
`limit` is clamped to 1..500 (default 100). Entries are newest first:
`{"success": true, "entries": [{"seq", "timestamp", "actor", "role", "action",
"details", "source_ip", "prev_hash", "entry_hash"}]}`.
Each entry's `entry_hash` = sha256 of its canonical JSON (without `entry_hash`)
including `prev_hash`, so the trail is hash-chained. The hash has no secret key: an edit
whose later hashes were recomputed is not detected (see the README's security model).

### GET /api/audit/verify
`{"success": true, "intact": true, "entries": 42, "first_bad_seq": null}`

### GET /api/user-scores
```json
{"success": true,
 "scores": [{"user": "alice", "score": 35, "level": "MEDIUM", "reasons": ["3 AUTH_FAILURE", "off-hours"]}],
 "alerts": [{"type": "BRUTE_FORCE" | "PASSWORD_SPRAY" | "CREDENTIAL_STUFFING",
             "source_ip": "203.0.113.7", "user": "admin" | null, "count": 12,
             "window_start": "...", "window_end": "...", "detail": "..."}]}
```
Detection is sliding-window: brute force = many failures against one user;
password spray = failures across many users from one IP; credential stuffing =
failures followed by a success from the same IP.

### GET /api/ai-investigate?window_id=N
Works with or without the chain.
`{"success": true, "window_id": 3, "status": "TAMPERED", "explanation": "...",
"source": "ollama" | "rule_based", "model": "llama3.2" | null}`.
Without `window_id`: one explanation per non-INTACT window under `"investigations": [...]`.

### POST /api/cloud-sync
`{"success": true, "configured": true, "synced": 3, "skipped": 5, "failed": 0,
"hash_changed": [2], "errors": ["..."], "message": "..."}`. `hash_changed` lists windows
whose hash differs from their last backup (investigate them).
When S3 is not configured: HTTP `503` with `{"success": false, "configured": false, "error": "Cloud sync is not configured (set SENTINEL_S3_BUCKET)"}`.
Only windows that actually uploaded are marked as synced.

## Python module interfaces (backend)

- `config` — paths and settings (see `backend/config.py`). Never hardcode `"logs.txt"`.
- `state_io` — `locked`, `read_json`, `write_json`, `write_text`, `append_line`.
- `vault_hash.window_hash(previous_hash, lines, version=2)` — the only window hash.
- `chain_client.get_client() -> (ChainClient | None, reason | None)` — see `backend/chain_client.py`.
- `verification_core.get_report() -> dict` — exactly the `/api/status` body above
  (without `success`). `dashboard_app` returns it as-is.
- `live_demo.tamper_window(window_id=None) -> {"window_id", "line_index"}` — raises
  `ValueError` if nothing can be tampered.
- `live_demo.archive_and_reset() -> {"archived_to": path}` — moves the vault files
  (everything except `live_demo.KEEP_ON_RESET`) into `config.ARCHIVE_DIR/<timestamp>/`, resets `hash_state.json` and
  appends the run (id range, archive folder, `last_window_hash`) to `archived_runs.json`.

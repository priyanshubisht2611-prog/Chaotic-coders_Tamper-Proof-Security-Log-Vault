"""
Dual custody ("four-eyes") for destructive actions.

A sensitive action only runs after TWO different admins agreed:
  1. someone with operator role or higher requests it  -> status PENDING
  2. a DIFFERENT admin approves it within APPROVAL_TTL_SECONDS
     -> the registered handler runs immediately and its result is stored.
An approval can also be rejected, or it expires. Every step is written to the
hash-chained audit trail. Identities always come from the authenticated API
key (the `principal` argument), never from the request body.

Approval records live in config.PENDING_FILE (a JSON list; decided records are
kept as history). Every read-modify-write holds the state_io lock, so two
admins approving at the same moment cannot both win.

Add a new action: write a handler(details) -> dict and add it to HANDLERS
(and to the action list in docs/API.md).
"""
import os
import shutil
import time
import uuid
from datetime import datetime, timedelta, timezone

import api_auth
import audit_trail
import chain_client
import config
import state_io

PENDING, APPROVED, REJECTED, EXPIRED = "PENDING", "APPROVED", "REJECTED", "EXPIRED"

class CustodyError(Exception):
    """A request that cannot be honoured. status_code is the HTTP status to return."""

    def __init__(self, message, status_code=400):
        super().__init__(message)
        self.status_code = status_code


# ---- action handlers --------------------------------------------------------------

def _reset_demo(details):
    """Move the vault files (logs, chain, state) into data/archive/<timestamp>/ and
    start fresh. Keys, audit trail, approvals, push tokens, deployment and
    archived_runs.json stay (live_demo.KEEP_ON_RESET). Evidence is moved, never deleted."""
    import live_demo   # imported here: live_demo is only needed when this runs
    return live_demo.archive_and_reset()


def _folders_with_unanchored_windows():
    """Archive folders (normalised absolute paths) of archived runs that hold
    windows the contract has not anchored yet. Their records are needed to
    anchor them; without them anchoring would stop at the gap for good."""
    import hash_windows   # imported here, like live_demo above
    client, _ = chain_client.get_client()
    anchored_until = client.next_window_id() if client is not None else 0
    return {os.path.normpath(os.path.join(config.DATA_DIR, run["archived_to"]))
            for run in hash_windows.load_archived_runs()
            if run["next_window_id"] > max(anchored_until, run["first_window_id"])}


def _purge_archive(details):
    """Delete archived snapshots older than `older_than_days` (default 30).
    This is the only way evidence is ever deleted, hence dual custody.

    A snapshot whose windows are not all anchored yet is kept ("kept_unanchored").
    Anchored windows of a purged snapshot are reported MISSING from then on:
    deleting anchored evidence can never be silent, not even with approval."""
    _check_purge_archive(details)
    days = details.get("older_than_days", 30)
    cutoff = time.time() - days * 86400
    archive = config.ARCHIVE_DIR
    purged, kept = [], []
    if os.path.isdir(archive):
        unanchored = _folders_with_unanchored_windows()
        for name in sorted(os.listdir(archive)):
            path = os.path.join(archive, name)
            if os.path.isdir(path) and os.path.getmtime(path) < cutoff:
                if os.path.normpath(path) in unanchored:
                    kept.append(name)
                    continue
                shutil.rmtree(path)
                purged.append(name)
    return {"purged": purged, "kept_unanchored": kept, "older_than_days": days}


def _rotate_keys(details):
    """Revoke principal `name`'s key (e.g. it leaked). The new key is NOT made
    here: it would end up in the approver's HTTP response, giving the approver
    a second identity and breaking the two-person rule. The key owner issues
    the new key on the server console with manage_keys.py instead."""
    name = details.get("name")
    api_auth.revoke_key(name)
    return {"name": name, "revoked": True,
            "next_step": f"On the server run: python backend/manage_keys.py rotate {name}"}


def _check_rotate_keys(details):
    name = details.get("name")
    if not any(p["name"] == name for p in api_auth.load_principals()):
        raise CustodyError("rotate_keys needs details.name of an existing principal")


def _check_purge_archive(details):
    days = details.get("older_than_days", 30)
    if not isinstance(days, int) or isinstance(days, bool) or days < 1:
        raise CustodyError("purge_archive needs details.older_than_days as a whole number >= 1")


HANDLERS = {
    "reset_demo": _reset_demo,
    "purge_archive": _purge_archive,
    "rotate_keys": _rotate_keys,
}
# Optional checks run when the request is made, so bad details fail early.
VALIDATORS = {
    "purge_archive": _check_purge_archive,
    "rotate_keys": _check_rotate_keys,
}


# ---- storage -------------------------------------------------------------------------

def _now():
    return datetime.now(timezone.utc)


def _iso(dt):
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse_iso(text):
    return datetime.strptime(text, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)


def _load():
    data = state_io.read_json(config.PENDING_FILE, default=[])
    return data if isinstance(data, list) else []


def _effective_status(record, now):
    """A PENDING record whose deadline has passed is EXPIRED."""
    if record.get("status") == PENDING and _parse_iso(record["expires_at"]) <= now:
        return EXPIRED
    return record.get("status")


def _public(record):
    """The Approval shape of docs/API.md."""
    keys = ("approval_id", "action", "details", "requested_by", "requested_at",
            "expires_at", "status", "decided_by", "decided_at")
    return {k: record.get(k) for k in keys}


def _audit(principal, action, details, source_ip):
    audit_trail.log_action(principal["name"], action, details,
                           role=principal.get("role"), source_ip=source_ip)


# ---- public API -------------------------------------------------------------------------

def request_action(principal, action, details=None, source_ip=None):
    """Create a PENDING approval requested by `principal`. Returns the Approval."""
    if action not in HANDLERS:
        raise CustodyError(f"Unknown action '{action}'. Allowed: {', '.join(sorted(HANDLERS))}")
    details = details or {}
    if not isinstance(details, dict):
        raise CustodyError("details must be a JSON object")
    if action in VALIDATORS:
        VALIDATORS[action](details)

    now = _now()
    record = {
        "approval_id": uuid.uuid4().hex,
        "action": action,
        "details": audit_trail.safe_details(details),
        "requested_by": principal["name"],
        "requested_at": _iso(now),
        "expires_at": _iso(now + timedelta(seconds=config.APPROVAL_TTL_SECONDS)),
        "status": PENDING,
        "decided_by": None,
        "decided_at": None,
    }
    with state_io.locked(config.PENDING_FILE):
        records = _load()
        records.append(record)
        state_io.write_json(config.PENDING_FILE, records)
    _audit(principal, "ACTION_REQUESTED",
           {"approval_id": record["approval_id"], "action": action, "details": record["details"]},
           source_ip)
    return _public(record)


def list_pending():
    """PENDING approvals that have not expired, oldest first."""
    now = _now()
    return [_public(r) for r in _load() if _effective_status(r, now) == PENDING]


def _decide(approval_id, principal, new_status, source_ip, reason=None):
    """Move a PENDING approval to APPROVED or REJECTED under the lock and return it."""
    now = _now()
    with state_io.locked(config.PENDING_FILE):
        records = _load()
        record = next((r for r in records if r.get("approval_id") == approval_id), None)
        if record is None:
            raise CustodyError("Approval not found", 404)
        status = _effective_status(record, now)
        if status == EXPIRED and record["status"] == PENDING:
            record["status"] = EXPIRED          # persist the expiry we just noticed
            state_io.write_json(config.PENDING_FILE, records)
            _audit(principal, "ACTION_EXPIRED", {"approval_id": approval_id,
                                                 "action": record["action"]}, source_ip)
            raise CustodyError("Approval has expired; request it again", 409)
        if status != PENDING:
            raise CustodyError(f"Approval is already {status}", 409)
        if new_status == APPROVED and record["requested_by"] == principal["name"]:
            raise CustodyError("You cannot approve your own request; "
                               "a different admin must approve it", 409)
        record["status"] = new_status
        record["decided_by"] = principal["name"]
        record["decided_at"] = _iso(now)
        if reason:
            record["reason"] = str(reason)[:500]
        state_io.write_json(config.PENDING_FILE, records)
    return record


def _store_result(record, result):
    """Save the handler result on the approval. Upserts, because reset_demo may
    have archived the approvals file while running."""
    with state_io.locked(config.PENDING_FILE):
        records = _load()
        for r in records:
            if r.get("approval_id") == record["approval_id"]:
                r["result"] = result
                break
        else:
            records.append(dict(record, result=result))
        state_io.write_json(config.PENDING_FILE, records)


def approve(approval_id, principal, source_ip=None):
    """A second admin approves; the action runs now.
    Returns (Approval, result). result["error"] is set if the handler failed."""
    if not api_auth.has_role(principal, "admin"):
        raise CustodyError("Only an admin can approve", 403)
    record = _decide(approval_id, principal, APPROVED, source_ip)
    _audit(principal, "ACTION_APPROVED",
           {"approval_id": approval_id, "action": record["action"],
            "requested_by": record["requested_by"]}, source_ip)
    try:
        result = HANDLERS[record["action"]](record.get("details") or {})
        if not isinstance(result, dict):
            result = {"value": result}
        audit_action = "ACTION_EXECUTED"
    except Exception as e:      # report the failure instead of hiding it
        # safe_message: a chain error may quote the RPC URL (API key in its path).
        result = {"error": f"{type(e).__name__}: {chain_client.safe_message(e)}"}
        audit_action = "ACTION_FAILED"
    _store_result(record, result)
    _audit(principal, audit_action,
           {"approval_id": approval_id, "action": record["action"], "result": result}, source_ip)
    return _public(record), result


def reject(approval_id, principal, reason=None, source_ip=None):
    """An admin rejects a pending approval (the requester may withdraw their own)."""
    record = _decide(approval_id, principal, REJECTED, source_ip, reason=reason)
    _audit(principal, "ACTION_REJECTED",
           {"approval_id": approval_id, "action": record["action"], "reason": reason}, source_ip)
    return _public(record)

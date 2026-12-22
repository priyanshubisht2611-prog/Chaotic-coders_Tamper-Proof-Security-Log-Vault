"""
Hash-chained audit trail of what operators and the system did.

This is separate from the monitored security logs: it records actions taken
through the API (dual-custody decisions, simulated attacks, alerts, ...).

Each line of config.AUDIT_FILE is one JSON entry:
    {"seq", "timestamp", "actor", "role", "action", "details", "source_ip",
     "prev_hash", "entry_hash"}
- entry_hash = sha256 of the entry's canonical JSON without entry_hash,
- prev_hash  = entry_hash of the previous entry ("0"*64 for the first one).

So editing, inserting or deleting any entry in the middle breaks the chain,
and verify_audit() reports the first bad entry. Limitation (stated honestly):
deleting entries at the END of the file, or rewriting the whole file, cannot be
detected from the file alone. That needs an external copy of the latest
entry_hash (for example anchoring it on-chain), which is future work.

Appends happen under the state_io lock so concurrent requests can never give
two entries the same seq or prev_hash.
"""
import hashlib
import json
import os
from datetime import datetime, timezone

import config
import state_io

GENESIS_HASH = "0" * 64
DEFAULT_LIMIT = 100
MAX_LIMIT = 500
MAX_DETAILS_CHARS = 4000       # keeps one client request from bloating the trail


def _now_iso():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _canonical(entry):
    return json.dumps(entry, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def compute_entry_hash(entry):
    """sha256 of the entry's canonical JSON, excluding the entry_hash field."""
    body = {k: v for k, v in entry.items() if k != "entry_hash"}
    return hashlib.sha256(_canonical(body).encode("utf-8")).hexdigest()


def safe_details(details):
    """Make details a JSON-safe dict of bounded size."""
    if details is None:
        return {}
    if not isinstance(details, dict):
        details = {"value": details}
    text = json.dumps(details, default=str, ensure_ascii=False)
    if len(text) > MAX_DETAILS_CHARS:
        return {"truncated": True, "preview": text[:MAX_DETAILS_CHARS]}
    return json.loads(text)


def _read_raw_lines():
    path = config.AUDIT_FILE
    if not os.path.exists(path):
        return []
    with open(path, "r", encoding="utf-8") as f:
        return [line for line in f.read().splitlines() if line.strip()]


def _chain_position():
    """(seq, prev_hash) for the next entry.

    seq is always "number of lines + 1", which is exactly what verify_audit()
    expects, so seq numbers never repeat even if the file was damaged.
    prev_hash is the last entry's entry_hash. If the last line is not a valid
    entry (corrupt or hand-edited), we chain onto the sha256 of that raw line
    instead of restarting at the genesis hash: the chain keeps going forward
    and verify_audit() still reports the bad line."""
    lines = _read_raw_lines()
    if not lines:
        return 1, GENESIS_HASH
    try:
        last = json.loads(lines[-1])
    except json.JSONDecodeError:
        last = None
    last_hash = last.get("entry_hash") if isinstance(last, dict) else None
    if not isinstance(last_hash, str):
        last_hash = hashlib.sha256(lines[-1].encode("utf-8")).hexdigest()
    return len(lines) + 1, last_hash


def log_action(actor, action, details=None, role=None, source_ip=None):
    """Append one chained entry and return it.

    actor/role must come from the authenticated principal (or a fixed system
    name such as "system"), never from a request body."""
    path = config.AUDIT_FILE
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with state_io.locked(path):
        seq, prev_hash = _chain_position()
        entry = {
            "seq": seq,
            "timestamp": _now_iso(),
            "actor": actor,
            "role": role,
            "action": action,
            "details": safe_details(details),
            "source_ip": source_ip,
            "prev_hash": prev_hash,
        }
        entry["entry_hash"] = compute_entry_hash(entry)
        # Write directly: state_io.append_line would try to take the same lock.
        with open(path, "a", encoding="utf-8", newline="\n") as f:
            f.write(_canonical(entry) + "\n")
            f.flush()
            os.fsync(f.fileno())
    return entry


def clamp_limit(limit):
    """limit -> 1..MAX_LIMIT (DEFAULT_LIMIT when missing or not a number)."""
    try:
        limit = int(limit)
    except (TypeError, ValueError):
        return DEFAULT_LIMIT
    return max(1, min(MAX_LIMIT, limit))


def read_audit(limit=DEFAULT_LIMIT):
    """Newest-first list of at most `limit` entries (unreadable lines skipped)."""
    entries = []
    for line in _read_raw_lines():
        try:
            entries.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return list(reversed(entries[-clamp_limit(limit):]))


def count_entries():
    return len(_read_raw_lines())


def verify_audit():
    """Walk the chain. Returns {"intact", "entries", "first_bad_seq"}.

    first_bad_seq is the sequence number at which the chain first breaks
    (the seq that entry should have had, if its own seq field was altered)."""
    lines = _read_raw_lines()
    prev_hash = GENESIS_HASH
    for index, line in enumerate(lines):
        expected_seq = index + 1
        try:
            entry = json.loads(line)
        except json.JSONDecodeError:
            return {"intact": False, "entries": len(lines), "first_bad_seq": expected_seq}
        ok = (
            isinstance(entry, dict)
            and entry.get("seq") == expected_seq
            and entry.get("prev_hash") == prev_hash
            and entry.get("entry_hash") == compute_entry_hash(entry)
        )
        if not ok:
            return {"intact": False, "entries": len(lines), "first_bad_seq": expected_seq}
        prev_hash = entry["entry_hash"]
    return {"intact": True, "entries": len(lines), "first_bad_seq": None}

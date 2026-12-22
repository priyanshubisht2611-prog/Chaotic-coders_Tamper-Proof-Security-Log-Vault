"""
The one verifier of Sentinel Vault. verify.py (CLI), dashboard_app.py
(/api/status) and live_demo.py all call get_report(), so they always agree.

How a window is judged (see the status table in docs/API.md):
1. Recompute the window's hash from the CURRENT lines of logs.txt (windows
   occupy consecutive lines, in hash_chain.json order).
2. If the blockchain is reachable, the on-chain anchor is the reference:
   - recomputed == anchor                        -> INTACT
   - recomputed != anchor                        -> TAMPERED (log edited)
   - local seal != anchor                        -> TAMPERED (hash_chain.json rewritten)
   - anchored but no local record / no log lines -> MISSING
   - not anchored yet, matches its local seal    -> PENDING_ANCHOR
3. Without a chain, windows are compared to their local seals only. A match
   is PENDING_ANCHOR, never INTACT, so nobody is told a window is protected
   by the blockchain when it is not. The chain structure is checked too: the
   first window must start at the expected id from the genesis hash (or, after
   a reset, from the last window hash of the archived run), and each record
   must link to the one before it.
4. A malformed record is TAMPERED on its own; the other windows are still judged.
5. Anchored windows of an archived run (archive_and_reset) are re-verified
   against their archive folder: left out of the report only while they are
   still INTACT there, otherwise reported (see _archived_rows).

get_report() is deliberately fast: it never calls the LLM explainer.
"""
import os
from datetime import datetime, timezone

import chain_client
import config
import hash_windows
import state_io
import vault_hash

CHAIN_FILE = config.CHAIN_FILE
LOG_FILE = config.LOG_FILE

INTACT = "INTACT"
TAMPERED = "TAMPERED"
MISSING = "MISSING"
PENDING_ANCHOR = "PENDING_ANCHOR"

# Prefix of chain.reason messages about unreadable local state files.
LOCAL_VAULT_ERROR = "Local vault error:"
# Prefix of chain.reason when a contract is configured but cannot be used: the
# anchors were NOT checked, so MISSING windows cannot be seen (verify.py exits 2).
CHAIN_UNAVAILABLE = "Contract configured but unavailable, anchors NOT checked:"


def _utc_now_iso():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def read_log_lines(path=None):
    """All lines of logs.txt, or of the log file at `path` (e.g. in an archive
    folder); [] if the file does not exist. Read as bytes and split on "\n"
    only, exactly like the sealer, so every verifier (and the blockchain
    scripts) hashes the same lines."""
    try:
        with open(path or LOG_FILE, "rb") as f:
            return vault_hash.split_log_lines(f.read())
    except FileNotFoundError:
        return []


def _safe_version(entry):
    """hash_version of an entry, or None if the entry is not a valid record."""
    try:
        return vault_hash.entry_version(entry)
    except (AttributeError, TypeError, ValueError):
        return None


def _row(entry, status, reason, recomputed=None, anchored_hash=None, batch_id=None, window_id=None):
    """One window in the exact shape of docs/API.md."""
    entry = entry if isinstance(entry, dict) else {}
    return {
        "window_id": entry.get("window_id") if window_id is None else window_id,
        "status": status,
        "reason": reason,
        # timestamp = seal time = END of the window. Its lines were appended
        # between window_start (the previous seal; null for the first window)
        # and window_end. Old records have no window_end: use the seal time.
        "timestamp": entry.get("timestamp"),
        "window_start": entry.get("window_start"),
        "window_end": entry.get("window_end") or entry.get("timestamp"),
        "num_lines": entry.get("num_lines"),
        "hash_version": _safe_version(entry) if entry else None,
        "sealed_hash": entry.get("window_hash"),
        "recomputed_hash": recomputed,
        "anchored_hash": anchored_hash,
        "anchored": anchored_hash is not None,
        "batch_id": batch_id,
    }


class LocalWindow:
    """One record of hash_chain.json, recomputed from the current logs.

    window_id   its id (for a malformed record: the id it should have had)
    recomputed  hash of its current log lines, or None if they are all gone
    problem     some of its log lines are gone (text) or None
    broken      the record does not fit the chain (wrong previous_hash, id gap,
                first window not starting from the run's start hash) or None
    error       the record itself is malformed (cannot be judged) or None
    """

    def __init__(self, entry, window_id):
        self.entry = entry
        self.window_id = window_id
        self.recomputed = None
        self.problem = None
        self.broken = None
        self.error = None


def recompute_local(chain, all_lines, first_id=0, first_previous=vault_hash.GENESIS_HASH):
    """Recompute every record of `chain` from `all_lines` (windows occupy
    consecutive lines, in chain order). Never raises: a malformed record is
    reported on that record only, so one bad entry cannot hide the others.
    Returns [LocalWindow]. Used by get_report() and by blockchain/anchor_to_chain.py.

    Windows are taken at their fixed positions; there is deliberately no search
    for a shifted window. A deleted or inserted line therefore also marks the
    windows after it TAMPERED (their lines moved); the first TAMPERED window is
    where the change happened. Searching for the seal at another offset would
    name only that window, but would also accept a forged line inserted
    BETWEEN two windows, because every window still matches somewhere.
    The one exception is a gap in the window ids: the lines of the removed
    record(s) are still in logs.txt, so the next window's lines are looked for
    after them. The gap itself is reported (MISSING, or "Chain broken").

    first_id: the id the first window must have (0, or the id after the last
    archived run). first_previous: the previous_hash the first window must have
    (GENESIS_HASH, or after a reset the last window hash of the archived run,
    see hash_windows.start_hash_of_run). Together these catch removal of the
    OLDEST records, which the previous_hash link alone cannot see."""
    out = []
    position = 0
    previous = None             # the LocalWindow before this one
    expected_id = first_id
    for i, entry in enumerate(chain):
        raw_id = entry.get("window_id") if isinstance(entry, dict) else None
        valid_id = isinstance(raw_id, int) and not isinstance(raw_id, bool)
        w = LocalWindow(entry, raw_id if valid_id else expected_id)
        out.append(w)
        after_gap = valid_id and raw_id > expected_id       # earlier record(s) removed
        expected_id = w.window_id + 1
        before, previous = previous, w
        if not isinstance(entry, dict):
            w.error = f"record #{i} of hash_chain.json is not a JSON object"
            continue
        if not valid_id:
            w.error = f"record #{i} of hash_chain.json has no integer window_id"
            continue
        try:
            n = int(entry.get("num_lines", 0))
            if n < 0:
                raise ValueError("negative")
        except (TypeError, ValueError):
            w.error = f"num_lines is not a valid count: {entry.get('num_lines')!r}"
            continue

        window_lines = all_lines[position: position + n]
        if after_gap and not vault_hash.matches_seal(entry, window_lines):
            found = _find_window(entry, all_lines, position)
            if found is not None:
                position = found
                window_lines = all_lines[position: position + n]
        position += n
        try:
            if n > 0 and not window_lines:
                w.problem = "its log lines are gone from logs.txt"
            else:
                w.recomputed = vault_hash.window_hash(
                    entry.get("previous_hash"), window_lines, version=vault_hash.entry_version(entry))
                if len(window_lines) < n:
                    w.problem = f"only {len(window_lines)} of its {n} log lines are left in logs.txt"
        except (TypeError, ValueError) as e:      # e.g. hash_version 3, or a non-text hash
            w.error = f"cannot recompute this record ({e})"
            w.recomputed = None
            continue

        # Offline, the chain structure is our only way to notice removed or
        # rewritten records. Every record must link to the one before it, and
        # the first one must start the chain.
        if before is None:
            # A vault that was never reset starts from the genesis hash; after a
            # reset the run continues from the archived run's last window hash.
            allowed = ((vault_hash.GENESIS_HASH, "", None) if first_previous == vault_hash.GENESIS_HASH
                       else (first_previous,))
            if entry.get("previous_hash") not in allowed:
                w.broken = ("the first window does not start from the genesis hash "
                            "(older window records were removed)"
                            if first_previous == vault_hash.GENESIS_HASH else
                            "the first window does not link to the last window hash of the "
                            "archived run (older window records were removed or rewritten)")
            elif w.window_id != first_id:
                w.broken = (f"the first window should have id {first_id}, not {w.window_id} "
                            "(older records were removed, or ids were renumbered)")
        elif not isinstance(before.entry, dict):
            pass                # the record before is malformed and already reported
        elif entry.get("previous_hash") != before.entry.get("window_hash"):
            w.broken = ("previous_hash does not match the previous window's seal "
                        "(a window record was removed or rewritten)")
        elif w.window_id != before.window_id + 1:
            w.broken = f"window id jumps from {before.window_id} to {w.window_id} (a record was removed)"
    return out


def _find_window(entry, all_lines, start):
    """First line index >= start where the lines of `entry` reproduce its seal, or None."""
    n = int(entry.get("num_lines", 0))
    for offset in range(start, len(all_lines) - n + 1):
        if vault_hash.matches_seal(entry, all_lines[offset: offset + n]):
            return offset
    return None


def _judge_malformed(w, anchored_hash=None, batch_id=None):
    return _row(w.entry, TAMPERED, f"Malformed window record: {w.error}",
                None, anchored_hash, batch_id, window_id=w.window_id)


def _judge_locally(w, why_not_anchored):
    """Status of a window that has no on-chain anchor to compare against."""
    entry, recomputed = w.entry, w.recomputed
    sealed = entry.get("window_hash")
    if w.problem:
        return _row(entry, TAMPERED, f"Window changed: {w.problem}", recomputed)
    if recomputed != sealed:
        return _row(entry, TAMPERED,
                    "Log lines changed since the window was sealed (recomputed hash differs from the local seal)",
                    recomputed)
    if w.broken:
        return _row(entry, TAMPERED, f"Chain broken: {w.broken}", recomputed)
    return _row(entry, PENDING_ANCHOR, f"Matches its local seal; {why_not_anchored}", recomputed)


def _judge_against_anchor(w, anchored_hash, batch_id):
    """Status of a local window that IS anchored on-chain."""
    if w.error:
        return _judge_malformed(w, anchored_hash, batch_id)
    entry, recomputed, problem = w.entry, w.recomputed, w.problem
    sealed = entry.get("window_hash")
    if recomputed is None:
        return _row(entry, MISSING, f"Anchored on-chain, but {problem}", None, anchored_hash, batch_id)
    if recomputed == anchored_hash and sealed == anchored_hash:
        return _row(entry, INTACT, "Matches the on-chain anchor", recomputed, anchored_hash, batch_id)
    if recomputed == anchored_hash:
        reason = ("Local record rewritten: the sealed hash in hash_chain.json differs from the "
                  "on-chain anchor (the log lines still match the anchor)")
    elif sealed == anchored_hash:
        reason = "Log lines changed since anchoring (recomputed hash differs from the on-chain anchor)"
        if problem:
            reason += f"; {problem}"
    elif recomputed == sealed:
        reason = ("Log lines AND the local seal were rewritten consistently; "
                  "only the on-chain anchor reveals it")
    else:
        reason = "Recomputed hash differs from both the on-chain anchor and the local seal"
    return _row(entry, TAMPERED, reason, recomputed, anchored_hash, batch_id)


def _anchor_of(result, recomputed):
    """The on-chain hash from a check_windows() result, as lowercase hex
    without 0x so it compares equal to our own hashes."""
    anchored = result.get("anchored_hash")
    if anchored:
        return vault_hash.from_bytes32(anchored)
    if result.get("state") == chain_client.MATCH:
        return recomputed       # a MATCH means the anchor equals what we sent
    return None


def _summary(windows):
    counts = {"total": len(windows), "intact": 0, "tampered": 0, "missing": 0, "pending_anchor": 0}
    for w in windows:
        counts[w["status"].lower()] += 1
    return counts


def _archived_rows(runs, archived_ids, checks):
    """Judge anchored windows that belong to an ARCHIVED run (archive_and_reset).

    Their anchors stay on-chain forever, so instead of calling them MISSING we
    re-verify them against the evidence in their archive folder. An archived
    window is left out of the report ONLY when its archived lines and seal
    still match its anchor. Every other archived window (tampered before or
    after the reset, record or folder gone) is reported, every time.

    Why no exceptions: archived_runs.json lives in the data folder, which an
    attacker may be able to edit. If it could also say "this window was
    already broken, do not report it", a forged entry could silence any
    anchored window. Hiding a window needs its real, intact evidence instead."""
    rows = []
    for index, run in enumerate(runs):
        ids = [wid for wid in archived_ids
               if int(run["first_window_id"]) <= wid < int(run["next_window_id"])]
        if not ids:
            continue
        folder = os.path.join(config.DATA_DIR, run["archived_to"])
        try:
            chain = state_io.read_json(os.path.join(folder, "hash_chain.json"), default=[])
            if not isinstance(chain, list):
                raise ValueError("hash_chain.json is not a list")
            lines = read_log_lines(os.path.join(folder, "logs.txt"))
        except (OSError, ValueError) as e:
            chain, lines = [], []
            unreadable = str(e)
        else:
            unreadable = None
        by_id = {w.window_id: w for w in recompute_local(
            chain, lines, int(run["first_window_id"]), hash_windows.start_hash_of_run(runs, index))}
        label = f"Archived in {run['archived_to']}"
        for wid in ids:
            result = checks[wid]
            anchored_hash = _anchor_of(result, None)
            w = by_id.get(wid)
            if w is None:
                if not os.path.isdir(folder):
                    why = "its archive folder is gone (purged or deleted)"
                elif unreadable:
                    why = f"the archive is unreadable: {unreadable}"
                else:
                    why = "its record is not in the archive"
                row = _row(None, MISSING, f"{label}: anchored on-chain, but {why}",
                           None, anchored_hash, result.get("batch_id"), window_id=wid)
            else:
                row = _judge_against_anchor(w, anchored_hash, result.get("batch_id"))
                row["reason"] = f"{label}: {row['reason']}"
            if row["status"] != INTACT:
                rows.append(row)
    return rows


def get_report():
    """The /api/status body from docs/API.md (without "success"). Never raises:
    an unreadable state file or chain error is explained in chain.reason."""
    chain_info = {"connected": False, "chain_id": None, "address": None, "reason": None}
    problems = []

    # Read the chain, the logs and the archived-run list under the chain lock,
    # so a concurrent archive_and_reset() or seal is never seen half done
    # (e.g. the old chain together with the new, empty logs.txt).
    chain, all_lines, runs = [], [], []
    try:
        with state_io.locked(CHAIN_FILE):
            try:
                chain = state_io.read_json(CHAIN_FILE, default=[])
                if not isinstance(chain, list):
                    raise ValueError(f"{CHAIN_FILE} does not contain a list of windows")
            except (ValueError, OSError) as e:
                chain = []
                problems.append(f"{LOCAL_VAULT_ERROR} hash_chain.json is unreadable: {e}")
            try:
                all_lines = read_log_lines()
            except OSError as e:
                problems.append(f"{LOCAL_VAULT_ERROR} logs.txt is unreadable: {e}")
            try:
                runs = hash_windows.load_archived_runs()
                first_id = hash_windows.first_window_id(runs)
                first_previous = hash_windows.run_start_hash(runs)
            except (ValueError, OSError, KeyError, TypeError) as e:
                runs, first_id, first_previous = [], 0, vault_hash.GENESIS_HASH
                problems.append(f"{LOCAL_VAULT_ERROR} archived_runs.json is unreadable: {e}")
    except (TimeoutError, OSError) as e:
        first_id, first_previous = 0, vault_hash.GENESIS_HASH
        problems.append(f"{LOCAL_VAULT_ERROR} the vault is locked by another process: {e}")

    local = recompute_local(chain, all_lines, first_id, first_previous)

    try:
        client, reason = chain_client.get_client()
    except Exception as e:   # get_client() should never raise; stay up if it does
        client, reason = None, f"Blockchain client error: {chain_client.safe_message(e)}"
    checks = None
    if client is not None:
        try:
            # A window whose lines are gone (or a malformed record) has no hash
            # to send; the chain then reports it as MISSING_LOCALLY.
            checks = client.check_windows(
                {w.window_id: w.recomputed for w in local if w.recomputed is not None})
            checks = {int(k): v for k, v in checks.items()}
            chain_info.update(connected=True, chain_id=client.chain_id, address=client.address)
        except Exception as e:  # ChainError or a transport error: fall back to local seals
            # safe_message: this reason is shown by the public /api/status route,
            # and transport errors quote the RPC URL (which may hold an API key).
            reason = f"Blockchain check failed: {chain_client.safe_message(e)}"
            checks = None

    windows = []
    seen = set()
    for w in local:
        seen.add(w.window_id)
        result = (checks or {}).get(w.window_id)
        not_anchored = result is None or result.get("state") == chain_client.NOT_ON_CHAIN
        if w.error:
            windows.append(_judge_malformed(
                w, None if not_anchored else _anchor_of(result, None),
                None if not_anchored else result.get("batch_id")))
        elif checks is None:
            windows.append(_judge_locally(w, f"not verified on-chain (chain offline: {reason})"))
        elif not_anchored:
            windows.append(_judge_locally(w, "not anchored on-chain yet"))
        else:
            windows.append(_judge_against_anchor(w, _anchor_of(result, w.recomputed), result.get("batch_id")))

    # Anchored windows with no local record: archived by a reset, or deleted.
    orphans = [wid for wid, result in sorted((checks or {}).items())
               if wid not in seen and result.get("state") != chain_client.NOT_ON_CHAIN]
    archived = [wid for wid in orphans
                if any(int(r["first_window_id"]) <= wid < int(r["next_window_id"]) for r in runs)]
    windows.extend(_archived_rows(runs, archived, checks or {}))
    for wid in orphans:
        if wid in archived:
            continue
        result = checks[wid]
        windows.append(_row(None, MISSING,
                            "Anchored on-chain, but its local record is gone from hash_chain.json",
                            None, _anchor_of(result, None), result.get("batch_id"), window_id=wid))

    windows.sort(key=lambda row: row["window_id"])
    if checks is None:
        if chain_client.contract_expected():
            reason = f"{CHAIN_UNAVAILABLE} {reason}"
        problems.insert(0, reason)
    chain_info["reason"] = "; ".join(p for p in problems if p) or None

    return {
        "generated_at": _utc_now_iso(),
        "window_seconds": config.WINDOW_SECONDS,
        "chain": chain_info,
        "summary": _summary(windows),
        "windows": windows,
    }

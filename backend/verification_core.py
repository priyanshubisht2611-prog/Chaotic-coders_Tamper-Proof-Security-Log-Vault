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
   by the blockchain when it is not.

get_report() is deliberately fast: it never calls the LLM explainer.
"""
from datetime import datetime, timezone

import chain_client
import config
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


def _utc_now_iso():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def recompute_hash(lines, previous_hash_hex, version=1):
    """LEGACY helper kept for old callers and tests; delegates to the shared
    vault_hash.window_hash. Version 1 is what this name always meant."""
    return vault_hash.window_hash(previous_hash_hex, lines, version=version)


def _read_log_lines():
    """All lines currently in logs.txt ([] if the file does not exist)."""
    try:
        with open(LOG_FILE, "rb") as f:
            return vault_hash.split_log_lines(f.read())
    except FileNotFoundError:
        return []


def _row(entry, status, reason, recomputed=None, anchored_hash=None, batch_id=None):
    """One window in the exact shape of docs/API.md."""
    entry = entry or {}
    return {
        "window_id": entry.get("window_id"),
        "status": status,
        "reason": reason,
        "timestamp": entry.get("timestamp"),
        "num_lines": entry.get("num_lines"),
        "hash_version": vault_hash.entry_version(entry) if entry else None,
        "sealed_hash": entry.get("window_hash"),
        "recomputed_hash": recomputed,
        "anchored_hash": anchored_hash,
        "anchored": anchored_hash is not None,
        "batch_id": batch_id,
    }


def _recompute_local(chain, all_lines):
    """For each local entry: (entry, recomputed hash or None if its lines are
    all gone, problem text or None). Lines are taken positionally."""
    out = []
    position = 0
    previous_entry = None
    for i, entry in enumerate(chain):
        if not isinstance(entry, dict) or not isinstance(entry.get("window_id"), int):
            raise ValueError(f"entry #{i} has no integer window_id")
        n = int(entry.get("num_lines", 0))
        window_lines = all_lines[position: position + n]
        position += n
        problem = None
        if n > 0 and not window_lines:
            recomputed = None
            problem = "its log lines are gone from logs.txt"
        else:
            recomputed = vault_hash.window_hash(
                entry.get("previous_hash"), window_lines, version=vault_hash.entry_version(entry))
            if len(window_lines) < n:
                problem = f"only {len(window_lines)} of its {n} log lines are left in logs.txt"
        # Offline, the chain link is our only way to notice a removed or
        # rewritten record in the middle of hash_chain.json.
        link_broken = (previous_entry is not None
                       and entry.get("previous_hash") != previous_entry.get("window_hash"))
        out.append((entry, recomputed, problem, link_broken))
        previous_entry = entry
    return out


def _judge_locally(entry, recomputed, problem, link_broken, why_not_anchored):
    """Status of a window that has no on-chain anchor to compare against."""
    sealed = entry.get("window_hash")
    if problem:
        return _row(entry, TAMPERED, f"Window changed: {problem}", recomputed)
    if recomputed != sealed:
        return _row(entry, TAMPERED,
                    "Log lines changed since the window was sealed (recomputed hash differs from the local seal)",
                    recomputed)
    if link_broken:
        return _row(entry, TAMPERED,
                    "previous_hash does not match the previous window's seal "
                    "(a window record was removed or rewritten)", recomputed)
    return _row(entry, PENDING_ANCHOR, f"Matches its local seal; {why_not_anchored}", recomputed)


def _judge_against_anchor(entry, recomputed, problem, anchored_hash, batch_id):
    """Status of a local window that IS anchored on-chain."""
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


def get_report():
    """The /api/status body from docs/API.md (without "success"). Never raises:
    an unreadable state file or chain error is explained in chain.reason."""
    chain_info = {"connected": False, "chain_id": None, "address": None, "reason": None}
    problems = []

    try:
        chain = state_io.read_json(CHAIN_FILE, default=[])
        if not isinstance(chain, list):
            raise ValueError(f"{CHAIN_FILE} does not contain a list of windows")
    except (ValueError, OSError) as e:
        chain = []
        problems.append(f"{LOCAL_VAULT_ERROR} hash_chain.json is unreadable: {e}")
    try:
        all_lines = _read_log_lines()
    except OSError as e:
        all_lines = []
        problems.append(f"{LOCAL_VAULT_ERROR} logs.txt is unreadable: {e}")

    try:
        local = _recompute_local(chain, all_lines)
    except (TypeError, ValueError) as e:     # malformed entries
        local = []
        problems.append(f"{LOCAL_VAULT_ERROR} hash_chain.json is malformed: {e!r}")

    try:
        client, reason = chain_client.get_client()
    except Exception as e:   # get_client() should never raise; stay up if it does
        client, reason = None, f"Blockchain client error: {e}"
    checks = None
    if client is not None:
        try:
            # A window whose lines are gone has no hash to send; the chain
            # then reports it as MISSING_LOCALLY.
            checks = client.check_windows(
                {e["window_id"]: r for e, r, _, _ in local if r is not None})
            checks = {int(k): v for k, v in checks.items()}
            chain_info.update(connected=True, chain_id=client.chain_id, address=client.address)
        except Exception as e:  # ChainError or a transport error: fall back to local seals
            reason = f"Blockchain check failed: {e}"
            checks = None

    windows = []
    seen = set()
    for entry, recomputed, problem, link_broken in local:
        wid = entry["window_id"]
        seen.add(wid)
        result = (checks or {}).get(wid)
        if checks is None:
            windows.append(_judge_locally(entry, recomputed, problem, link_broken,
                                          f"not verified on-chain (chain offline: {reason})"))
        elif result is None or result.get("state") == chain_client.NOT_ON_CHAIN:
            windows.append(_judge_locally(entry, recomputed, problem, link_broken,
                                          "not anchored on-chain yet"))
        else:
            windows.append(_judge_against_anchor(entry, recomputed, problem,
                                                 _anchor_of(result, recomputed), result.get("batch_id")))

    # Anchored windows with no local record at all: evidence was deleted.
    for wid, result in sorted((checks or {}).items()):
        if wid in seen or result.get("state") == chain_client.NOT_ON_CHAIN:
            continue
        row = _row(None, MISSING,
                   "Anchored on-chain, but its local record is gone from hash_chain.json",
                   None, _anchor_of(result, None), result.get("batch_id"))
        row["window_id"] = wid
        windows.append(row)

    windows.sort(key=lambda w: w["window_id"])
    if checks is None:
        problems.insert(0, reason)
    chain_info["reason"] = "; ".join(p for p in problems if p) or None

    return {
        "generated_at": _utc_now_iso(),
        "window_seconds": config.WINDOW_SECONDS,
        "chain": chain_info,
        "summary": _summary(windows),
        "windows": windows,
    }


def get_all_window_statuses():
    """Compatibility wrapper for old callers: (windows, chain reason or None)."""
    report = get_report()
    return report["windows"], report["chain"]["reason"]

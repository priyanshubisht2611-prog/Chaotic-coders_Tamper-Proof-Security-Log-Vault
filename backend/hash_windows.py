"""
Seals new log lines into hash-chained windows (hash_chain.json).

Every WINDOW_SECONDS (config / env SENTINEL_WINDOW_SECONDS) this script takes
the complete log lines that were added to logs.txt since the last window,
hashes them with vault_hash.window_hash (version 2) chained to the previous
window, and appends one entry to hash_chain.json. When a blockchain client is
available, the new windows are then anchored on-chain.

Design notes (why it works this way):
- hash_chain.json is the source of truth. The number of lines already sealed
  is the sum of "num_lines" over the chain, exactly how the verifier walks
  logs.txt (if lines were deleted or inserted before the newest window, the
  sealer finds where that window's lines are now, so new logs are never
  skipped or sealed twice). hash_state.json is only a cache and is repaired
  when it lags behind the chain, but it never lowers the next window id: if it
  remembers windows whose records were deleted, their ids are not reused.
- Window ids are never reused, not even after archive_and_reset(): the
  on-chain anchors of the archived windows stay on the blockchain forever, so
  a new window 0 would collide with the old anchor 0. archived_runs.json
  records which id range each archived run used; a fresh vault continues after
  the highest of them.
- The hash chain does not restart either. The contract's window sequence is
  append-only and contiguous, so the first window after a reset links to the
  last window hash of the archived run (archived_runs.json "last_window_hash",
  which is the anchored lastWindowHash when that run was anchored). Only a
  vault that was never reset starts from GENESIS_HASH. Windows of an archived
  run that were never anchored are anchored first, from their archive folder
  (chain_for_anchoring), so the on-chain sequence has no gap.
- Each entry stores window_start (the previous seal) and window_end (this
  seal), so it says exactly which period its lines were appended in. The loop
  seals on wall-clock boundaries (e.g. on the hour for 3600 s windows).
- Only complete lines (ending in a newline) are sealed. A line that is still
  being written stays in logs.txt until it is finished.
- The whole read-chain / write-chain / write-state step runs under the chain
  file's lock and uses atomic writes, so a crash or a parallel API request
  can never leave a half-written chain behind.

Run:  python backend/hash_windows.py            (loop forever)
      python backend/hash_windows.py --once     (seal what is there, then exit)
The window length is SENTINEL_WINDOW_SECONDS (config.WINDOW_SECONDS) only, so the
sealer and /api/status (window_seconds) always agree.
"""
import argparse
import os
import sys
import time
from datetime import datetime, timezone

import chain_client
import config
import state_io
import vault_hash

LOG_FILE = config.LOG_FILE
CHAIN_FILE = config.CHAIN_FILE
STATE_FILE = config.STATE_FILE
WINDOW_SECONDS = config.WINDOW_SECONDS
# Not archived by archive_and_reset(): it is what keeps window ids unique across resets.
ARCHIVED_RUNS_FILE = config.data_path("archived_runs.json")

EMPTY_STATE = {"last_position": 0, "next_window_id": 0}


def utc_now_iso():
    """Current time as ISO-8601 UTC, e.g. 2026-12-22T09:00:00Z."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _is_hash(value):
    """True for a hash in hash_chain.json format: 64 lowercase hex chars, no 0x."""
    return isinstance(value, str) and len(value) == 64 and all(c in "0123456789abcdef" for c in value)


def load_archived_runs():
    """[{"first_window_id", "next_window_id", "archived_to", "archived_at",
    "last_window_hash"}, ...]: the window id range
    [first, next) used by each archived vault run, the archive folder (relative
    to DATA_DIR) that holds its evidence, and the hash the next run links to.
    Runs archived before "last_window_hash" was recorded do not have it."""
    runs = state_io.read_json(ARCHIVED_RUNS_FILE, default=[])
    ok = isinstance(runs, list) and all(
        isinstance(r, dict) and isinstance(r.get("first_window_id"), int)
        and isinstance(r.get("next_window_id"), int) and isinstance(r.get("archived_to"), str)
        and (r.get("last_window_hash") is None or _is_hash(r.get("last_window_hash")))
        for r in runs)
    if not ok:
        raise ValueError(f"{ARCHIVED_RUNS_FILE} is not a valid list of archived runs")
    return runs


def first_window_id(runs=None):
    """Id of the first window of the CURRENT run: right after every archived run."""
    runs = load_archived_runs() if runs is None else runs
    return max([r["next_window_id"] for r in runs] + [0])


def start_hash_of_run(runs, index):
    """previous_hash that the first window of runs[index] must have
    (index == len(runs): the current run).

    The first run starts from GENESIS_HASH. Every later run continues the hash
    chain: it links to the "last_window_hash" recorded when the run before it
    was archived. A run archived by an older version has no such record; the
    run after it started from GENESIS_HASH, so that is still what is expected."""
    if index <= 0:
        return vault_hash.GENESIS_HASH
    return runs[index - 1].get("last_window_hash") or vault_hash.GENESIS_HASH


def run_start_hash(runs=None):
    """previous_hash of the first window of the CURRENT run: GENESIS_HASH for a
    vault that was never reset, else the last window hash of the archived run."""
    runs = load_archived_runs() if runs is None else runs
    return start_hash_of_run(runs, len(runs))


def archived_runs_to_anchor(next_window_id, runs=None):
    """Archived runs that still have windows the contract has not anchored
    (ids >= next_window_id), oldest first, as
    [{"run": run, "folder": absolute archive folder, "chain": its hash_chain.json}].
    Raises ValueError naming the folder if such a run's archive is gone or
    unreadable: those windows can then never be anchored, and nothing after
    them either (the contract only takes window ids in order)."""
    runs = load_archived_runs() if runs is None else runs
    out = []
    for run in sorted(runs, key=lambda r: r["first_window_id"]):
        if run["next_window_id"] <= max(next_window_id, run["first_window_id"]):
            continue
        folder = os.path.join(config.DATA_DIR, run["archived_to"])
        try:
            if not os.path.isdir(folder):
                raise OSError("the folder does not exist")
            chain = state_io.read_json(os.path.join(folder, "hash_chain.json"), default=[])
            if not isinstance(chain, list):
                raise ValueError("hash_chain.json is not a list")
        except (OSError, ValueError) as e:
            raise ValueError(
                f"windows {max(next_window_id, run['first_window_id'])}..{run['next_window_id'] - 1} were never "
                f"anchored and must be anchored from their archive {run['archived_to']}, which is missing or "
                f"unreadable ({e}). Restore that folder; until then nothing newer can be anchored.") from None
        out.append({"run": run, "folder": folder, "chain": chain})
    return out


def unanchored_archived_entries(item, next_window_id):
    """The records of one archived_runs_to_anchor() item that are not anchored yet."""
    run = item["run"]
    return [e for e in item["chain"]
            if isinstance(e, dict) and isinstance(e.get("window_id"), int)
            and next_window_id <= e["window_id"]
            and run["first_window_id"] <= e["window_id"] < run["next_window_id"]]


def chain_for_anchoring(next_window_id, runs=None):
    """The entries to give chain_client.anchor_pending(): the sealed records of
    archived runs that were never anchored (the contract only takes window ids
    in order, so they must go first), then the current hash_chain.json."""
    archived = []
    for item in archived_runs_to_anchor(next_window_id, runs):
        archived += unanchored_archived_entries(item, next_window_id)
    return archived + load_chain()


def load_chain():
    return state_io.read_json(CHAIN_FILE, default=[])


def save_chain(chain):
    state_io.write_json(CHAIN_FILE, chain)


def load_state():
    """Where the last seal stopped: byte position in logs.txt, next window id and
    the last window hash. A cache of what hash_chain.json says (see reconcile_state)."""
    return state_io.read_json(STATE_FILE, default=dict(EMPTY_STATE))


def save_state(state):
    state_io.write_json(STATE_FILE, state)


def get_last_hash(chain, runs=None):
    """previous_hash for the next window. For an empty chain: GENESIS_HASH in a
    vault that was never reset, else the last window hash of the archived run
    (see run_start_hash)."""
    if not chain:
        return run_start_hash(runs)
    return chain[-1]["window_hash"]


def _complete_part(data):
    """The bytes of `data` up to and including its last newline. Anything after
    that is a line still being written and must not be sealed yet."""
    end = data.rfind(b"\n")
    return data[: end + 1] if end >= 0 else b""


def read_new_lines(last_position):
    """Complete lines added to logs.txt after byte `last_position`.
    Returns (lines, new_position); a trailing partial line is left for later."""
    if not os.path.exists(LOG_FILE):
        return [], last_position
    with open(LOG_FILE, "rb") as f:
        f.seek(last_position)
        data = _complete_part(f.read())
    lines = vault_hash.split_log_lines(data)
    return lines, last_position + len(data)


def _complete_lines():
    """The complete lines of logs.txt (a line still being written is left out)."""
    if not os.path.exists(LOG_FILE):
        return []
    with open(LOG_FILE, "rb") as f:
        return vault_hash.split_log_lines(_complete_part(f.read()))


def _byte_length(lines):
    """Number of bytes `lines` take up in logs.txt."""
    return sum(len(vault_hash.encode_log_text(line)) for line in lines)


def _num_lines(entry):
    try:
        return max(int(entry.get("num_lines", 0)), 0)
    except (AttributeError, TypeError, ValueError):
        return 0


def _window_fits(entry, lines, start):
    """True if lines[start:start + num_lines] reproduce the seal of `entry`."""
    n = _num_lines(entry)
    window = lines[start:start + n]
    return start >= 0 and len(window) == n and vault_hash.matches_seal(entry, window)


def _line_index_at(lines, position):
    """Index of the line that starts at byte `position`, or None if no line does."""
    offset = 0
    for index, line in enumerate(lines):
        if offset == position:
            return index
        offset += len(vault_hash.encode_log_text(line))
    return len(lines) if offset == position else None


def _sealed_line_count(chain, lines, cached_position=None):
    """(how many lines at the start of `lines` are already sealed, warning or None).

    The sealed part ends right after the newest window's lines, which must
    reproduce its seal there. Normally that is where hash_state.json stopped
    (cached_position) and also after sum(num_lines) lines. If lines were
    deleted or inserted before the newest window, neither fits any more: new
    honest lines would be skipped, or sealed lines sealed again. Then we look
    for where the newest window's lines are now."""
    expected = sum(_num_lines(e) for e in chain)
    if not chain or not isinstance(chain[-1], dict):
        return expected, None
    newest = chain[-1]
    n = _num_lines(newest)
    cached = _line_index_at(lines, cached_position) if _is_int(cached_position) else None
    for end in (cached, expected):
        if end is not None and (n == 0 or _window_fits(newest, lines, end - n)):
            return end, None
    first = (newest.get("lines") or [None])[0]       # cheap filter before hashing
    for start in range(len(lines) - n, -1, -1):
        if first is not None and vault_hash.display_line(vault_hash.canonical_line(lines[start])) != first:
            continue
        if _window_fits(newest, lines, start):
            return start + n, (f"lines were deleted or inserted before window {newest.get('window_id')}; "
                               "new lines are taken from after its sealed lines. Run backend/verify.py.")
    return expected, (f"the log lines of window {newest.get('window_id')} were changed or deleted, so it is "
                      f"unclear which lines are new; lines after line {expected} are sealed next. "
                      "Run backend/verify.py.")


def _is_int(value):
    return isinstance(value, int) and not isinstance(value, bool)


def reconcile_state(chain, state):
    """The state to seal from: {"last_position", "next_window_id", "last_window_hash"}.

    hash_chain.json is the source of truth for how many lines are sealed and
    which id comes next; hash_state.json is a cache and is repaired when it is
    stale. One exception: the cache never lowers the next window id. If it
    remembers MORE windows than hash_chain.json holds, records were deleted.
    Their ids may already be anchored, and their lines are sealed, so the
    sealer continues after them (and links to the deleted window's hash) instead
    of reusing the id and sealing the lines again."""
    state = state if isinstance(state, dict) else {}
    cached_next, cached_position = state.get("next_window_id"), state.get("last_position")
    ids = [e["window_id"] for e in chain if isinstance(e, dict) and _is_int(e.get("window_id"))]
    next_id = max(ids + [first_window_id() - 1]) + 1
    lines = _complete_lines()
    # The cached position counts only if the cache was written after the newest seal.
    count, warning = _sealed_line_count(chain, lines, cached_position if cached_next == next_id else None)
    if warning:
        print(f"[hash_windows] WARNING: {warning}")
    expected = {
        "last_position": _byte_length(lines[:count]),
        "next_window_id": next_id,
        "last_window_hash": get_last_hash(chain),
    }
    if _is_int(cached_next) and cached_next > next_id:
        print(f"[hash_windows] WARNING: hash_state.json remembers windows up to {cached_next - 1}, but "
              f"hash_chain.json ends before that: window records were deleted. Their ids are not reused. "
              "Run backend/verify.py.")
        expected["next_window_id"] = cached_next
        if _is_int(cached_position) and expected["last_position"] <= cached_position <= _byte_length(lines):
            expected["last_position"] = cached_position
        if _is_hash(state.get("last_window_hash")):
            expected["last_window_hash"] = state["last_window_hash"]
    if any(state.get(k) != expected[k] for k in ("last_position", "next_window_id")):
        print(f"[hash_windows] hash_state.json was out of sync ({state}); resynced to {expected}.")
    return expected


def seal_once():
    """Seal all complete, not-yet-sealed log lines into ONE new window.
    Returns the new chain entry, or None if there was nothing new."""
    config.ensure_data_dir()
    with state_io.locked(CHAIN_FILE):
        chain = load_chain()
        state = reconcile_state(chain, load_state())
        lines, new_position = read_new_lines(state["last_position"])
        if not lines:
            save_state(state)
            return None

        window_id = state["next_window_id"]
        previous_hash = state["last_window_hash"]
        now = utc_now_iso()
        entry = {
            "window_id": window_id,
            "timestamp": now,
            # The lines were appended after the previous seal and before this one.
            "window_start": (chain[-1].get("window_end") or chain[-1].get("timestamp")) if chain else None,
            "window_end": now,
            "num_lines": len(lines),
            # A readable copy for humans; verification always re-reads logs.txt.
            "lines": [vault_hash.display_line(vault_hash.canonical_line(l)) for l in lines],
            "previous_hash": previous_hash,
            "window_hash": vault_hash.window_hash(previous_hash, lines, version=vault_hash.HASH_VERSION),
            "hash_version": vault_hash.HASH_VERSION,
        }
        chain.append(entry)
        save_chain(chain)
        save_state({"last_position": new_position, "next_window_id": window_id + 1,
                    "last_window_hash": entry["window_hash"]})
        return entry


def anchor_new_windows():
    """Anchor sealed windows on-chain if a chain client is available.
    Returns a short human-readable message saying what really happened."""
    client, reason = chain_client.get_client()
    if client is None:
        return f"not anchored (chain offline: {reason})"
    try:
        result = client.anchor_pending(chain_for_anchoring(client.next_window_id()))
    except Exception as e:  # ChainError or a transport error: keep sealing locally
        return f"not anchored (anchoring failed: {chain_client.safe_message(e)})"
    anchored = result.get("anchored") or []
    if not anchored:
        return "nothing new to anchor"
    return f"anchored windows {anchored} in batch {result.get('batch_id')}"


def seconds_until_next_boundary(now, window_seconds):
    """Seconds from unix time `now` to the next multiple of window_seconds, so
    windows end on the wall clock (e.g. 10:00, 11:00) instead of drifting."""
    remaining = window_seconds - (now % window_seconds)
    return remaining if remaining > 0 else window_seconds


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Seal logs.txt into hash-chained windows. "
                    "Window length: SENTINEL_WINDOW_SECONDS (default 3600).")
    parser.add_argument("--once", action="store_true", help="seal what is available now and exit")
    parser.add_argument("--no-anchor", action="store_true", help="do not anchor on the blockchain")
    args = parser.parse_args(argv)

    def one_round():
        entry = seal_once()
        if entry is None:
            print("No new complete log lines, nothing sealed.")
            return
        print(f"Window {entry['window_id']}: {entry['num_lines']} lines sealed -> "
              f"{entry['window_hash'][:16]}...")
        if not args.no_anchor:
            print(f"  Blockchain: {anchor_new_windows()}")

    print(f"Log file: {LOG_FILE}")
    if args.once:
        one_round()
        return 0
    print(f"Hashing started. Window size = {WINDOW_SECONDS} seconds "
          "(set SENTINEL_WINDOW_SECONDS to change). Press Ctrl+C to stop.")
    try:
        while True:
            time.sleep(seconds_until_next_boundary(time.time(), WINDOW_SECONDS))
            one_round()
    except KeyboardInterrupt:
        print("Stopped.")
    return 0


if __name__ == "__main__":
    sys.exit(main())

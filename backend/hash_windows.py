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
  logs.txt. hash_state.json is only a cache; if it disagrees with the chain
  (e.g. after a reset) it is repaired instead of trusted, so new logs are
  never skipped and window ids never jump.
- Window ids are never reused, not even after archive_and_reset(): the
  on-chain anchors of the archived windows stay on the blockchain forever, so
  a new window 0 would collide with the old anchor 0. archived_runs.json
  records which id range each archived run used; a fresh vault continues after
  the highest of them.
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


def load_archived_runs():
    """[{"first_window_id", "next_window_id", "archived_to", "archived_at"}, ...]:
    the window id range [first, next) used by each archived vault run, and the
    archive folder (relative to DATA_DIR) that holds its evidence."""
    runs = state_io.read_json(ARCHIVED_RUNS_FILE, default=[])
    ok = isinstance(runs, list) and all(
        isinstance(r, dict) and isinstance(r.get("first_window_id"), int)
        and isinstance(r.get("next_window_id"), int) and isinstance(r.get("archived_to"), str)
        for r in runs)
    if not ok:
        raise ValueError(f"{ARCHIVED_RUNS_FILE} is not a valid list of archived runs")
    return runs


def first_window_id(runs=None):
    """Id of the first window of the CURRENT run: right after every archived run."""
    runs = load_archived_runs() if runs is None else runs
    return max([r["next_window_id"] for r in runs] + [0])


def load_chain():
    return state_io.read_json(CHAIN_FILE, default=[])


def save_chain(chain):
    state_io.write_json(CHAIN_FILE, chain)


def load_state():
    """Where the last seal stopped: byte position in logs.txt and next window id.
    This is a cache of what hash_chain.json says (see reconcile_state)."""
    return state_io.read_json(STATE_FILE, default=dict(EMPTY_STATE))


def save_state(state):
    state_io.write_json(STATE_FILE, state)


def get_last_hash(chain):
    """previous_hash for the next window: genesis for an empty chain."""
    if not chain:
        return vault_hash.GENESIS_HASH
    return chain[-1]["window_hash"]


def hash_window(lines, previous_hash, version=1):
    """LEGACY helper kept for old callers and tests: delegates to the one shared
    vault_hash.window_hash. Defaults to version 1 because that is what this name
    always meant; new seals call vault_hash.window_hash (version 2) directly."""
    return vault_hash.window_hash(previous_hash, lines, version=version)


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


def _offset_after_lines(n_lines):
    """Byte offset just after the first `n_lines` complete lines of logs.txt
    (or the end of the complete part if the file has fewer lines)."""
    if not os.path.exists(LOG_FILE):
        return 0
    with open(LOG_FILE, "rb") as f:
        data = _complete_part(f.read())
    offset = 0
    for _ in range(n_lines):
        nl = data.find(b"\n", offset)
        if nl < 0:
            break
        offset = nl + 1
    return offset


def reconcile_state(chain, state):
    """Derive the correct state from the chain and warn if hash_state.json was stale.

    The chain says how many lines are sealed and which id comes next; byte
    positions are recomputed from logs.txt, so an edited line or a reset can
    no longer make the sealer skip new logs or reuse an old window id."""
    sealed_lines = sum(int(e.get("num_lines", 0)) for e in chain)
    expected = {
        "last_position": _offset_after_lines(sealed_lines),
        "next_window_id": (chain[-1]["window_id"] + 1) if chain else first_window_id(),
    }
    if state != expected:
        print(f"[hash_windows] hash_state.json was out of sync ({state}); "
              f"resynced from hash_chain.json to {expected}.")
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
        previous_hash = get_last_hash(chain)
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
        save_state({"last_position": new_position, "next_window_id": window_id + 1})
        return entry


def anchor_new_windows():
    """Anchor sealed windows on-chain if a chain client is available.
    Returns a short human-readable message saying what really happened."""
    client, reason = chain_client.get_client()
    if client is None:
        return f"not anchored (chain offline: {reason})"
    try:
        result = client.anchor_pending(load_chain())
    except Exception as e:  # ChainError or a transport error: keep sealing locally
        return f"not anchored (anchoring failed: {e})"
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

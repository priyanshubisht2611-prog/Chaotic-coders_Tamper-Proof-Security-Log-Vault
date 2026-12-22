"""
Sentinel Vault - live attack demo.

Runs the whole scenario end-to-end in one script: log lines are sealed into
hash-chained windows, anchored on the blockchain (if one is available),
verified, and then two attacks are run and checked:
  1. one log line inside a sealed window is modified,
  2. the newest window's record is deleted from hash_chain.json.

Works with or without a blockchain. Without one, the demo says so honestly:
an edited line is still caught by the local seal, but a deleted newest window
cannot be detected - that gap is exactly what on-chain anchoring closes.

The previous vault files are ARCHIVED (moved to data/archive/<timestamp>/),
never deleted. To keep your real vault untouched, point the demo at another
folder:  SENTINEL_DATA_DIR=/tmp/sv-demo python backend/live_demo.py

With a chain: start "npx hardhat node" and deploy the contract first (see the
blockchain README). Window ids continue after a reset (they are never reused),
so the anchors of earlier runs stay valid and never collide with new windows,
and the first new window links to the last window hash of the archived run, so
new windows are anchored as the next batch of the same contract.

This module also provides tamper_window() and archive_and_reset(), used by the
API (/api/simulate-attack and the dual-custody "reset_demo" action).
"""
import os
import random
import shutil
import sys
import time
import warnings
from datetime import datetime, timezone

import chain_client
import config
import hash_windows
import state_io
import vault_hash
import verification_core as vc

LOG_FILE = config.LOG_FILE
CHAIN_FILE = config.CHAIN_FILE
STATE_FILE = config.STATE_FILE
ARCHIVE_DIR = config.ARCHIVE_DIR

# archive_and_reset() moves EVERYTHING in the data folder into the archive,
# except these, which must survive a reset:
#   api_keys.json         moving it would lock every admin out
#   audit_log.jsonl       the hash-chained audit trail that records this very reset
#   pending_approvals.json  the dual-custody approval that triggered the reset
#   fcm_tokens.json       registered push-notification devices
#   deployment.json       the contract address (else the chain looks offline)
#   archived_runs.json    keeps window ids unique across resets (see hash_windows)
#   archive/              earlier archives
# Lock files (*.lock) and in-flight temp files (.tmp-*) also stay.
KEEP_ON_RESET = {
    os.path.basename(config.API_KEYS_FILE),
    os.path.basename(config.AUDIT_FILE),
    os.path.basename(config.PENDING_FILE),
    os.path.basename(config.FCM_TOKENS_FILE),
    os.path.basename(config.DEPLOYMENT_FILE),
    os.path.basename(hash_windows.ARCHIVED_RUNS_FILE),
    os.path.basename(ARCHIVE_DIR),
}

TAMPER_MARKER = " [TAMPERED_BY_DEMO]"

EVENT_TYPES = ["AUTH_SUCCESS", "AUTH_FAILURE", "FILE_ACCESS", "FILE_MODIFIED", "PERMISSION_CHANGE"]
USERS = ["alice", "bob", "carol", "dave_admin", "eva", "mallory"]
IPS = ["192.168.1.10", "10.0.4.15", "172.16.0.88", "198.51.100.24", "203.0.113.7"]


# ---- reusable operations (also used by the API) ------------------------------

def make_log_line():
    event = random.choice(EVENT_TYPES)
    ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    return f"[{ts}] {event} user={random.choice(USERS)} ip={random.choice(IPS)}"


def seal_demo_window(num_lines=5):
    """Append `num_lines` fresh log lines and seal them as one window with the
    real sealer (hash_windows.seal_once), so the demo uses the same hash and
    the same files as production. Returns the new chain entry."""
    for _ in range(num_lines):
        state_io.append_line(LOG_FILE, make_log_line())
    return hash_windows.seal_once()


def _window_positions(chain):
    """{window_id: (index of its first line in logs.txt, num_lines)}."""
    positions, start = {}, 0
    for entry in chain:
        n = int(entry.get("num_lines", 0))
        positions[entry["window_id"]] = (start, n)
        start += n
    return positions


def tamper_window(window_id=None):
    """Change ONE log line inside a sealed window (demo attack). Never deletes files.

    window_id: the window to attack. Default: the newest INTACT window, or, when
    no window is INTACT (e.g. the chain is offline), the newest PENDING_ANCHOR one.
    Returns {"window_id", "line_index"}; line_index is the 0-based index of the
    changed line inside the window. Raises ValueError if nothing can be tampered."""
    if window_id is None:
        windows = vc.get_report()["windows"]
        candidates = ([w for w in windows if w["status"] == vc.INTACT]
                      or [w for w in windows if w["status"] == vc.PENDING_ANCHOR])
        if not candidates:
            raise ValueError("No intact window to tamper with")
        window_id = max(w["window_id"] for w in candidates)

    with state_io.locked(LOG_FILE):            # log_generator waits; no line is lost
        positions = _window_positions(state_io.read_json(CHAIN_FILE, default=[]))
        if window_id not in positions:
            raise ValueError(f"Window {window_id} has no local record")
        start, n = positions[window_id]
        try:
            with open(LOG_FILE, "rb") as f:
                lines = vault_hash.split_log_lines(f.read())
        except FileNotFoundError:
            lines = []
        if n == 0 or start + n > len(lines):
            raise ValueError(f"Window {window_id} has no log lines left to tamper with")

        line_index = n // 2
        original = lines[start + line_index]
        lines[start + line_index] = vault_hash.canonical_line(original) + TAMPER_MARKER + "\n"
        # Write bytes, so every other line keeps its exact original bytes.
        state_io.write_bytes(LOG_FILE, vault_hash.encode_log_text("".join(lines)))
    return {"window_id": window_id, "line_index": line_index}


def _move(src, dst):
    """shutil.move with a short retry: on Windows a reader may hold the file open."""
    for _ in range(50):
        try:
            shutil.move(src, dst)
            return
        except PermissionError:
            time.sleep(0.02)
    shutil.move(src, dst)


def _files_to_archive():
    """Names in DATA_DIR that archive_and_reset() moves (see KEEP_ON_RESET)."""
    if not os.path.isdir(config.DATA_DIR):
        return []
    return sorted(name for name in os.listdir(config.DATA_DIR)
                  if name not in KEEP_ON_RESET
                  and not name.endswith(".lock") and not name.startswith(".tmp-"))


def _anchored_tip():
    """(first window id after every window anchored on-chain, lastWindowHash of
    the newest batch). (0, None) if nothing is anchored or the chain is offline."""
    client, _ = chain_client.get_client()
    if client is None:
        return 0, None
    try:
        batches = client.anchored_batches()
    except Exception as e:  # chain trouble must not block a reset; local ids still count
        print(f"[live_demo] could not read on-chain batches during reset: {chain_client.safe_message(e)}")
        return 0, None
    if not batches:
        return 0, None
    newest = max(batches, key=lambda b: int(b["last_window_id"]))
    return int(newest["last_window_id"]) + 1, newest.get("last_window_hash")


def _run_end_hash(chain, runs, next_id, after_anchors, anchored_last_hash):
    """Hash of window next_id - 1, the newest window of the global sequence when
    this run is archived. The first window of the next run links to it, so the
    hash chain and the contract's append-only sequence continue across a reset.

    - All of it anchored (the newest anchor is window next_id - 1): the on-chain
      lastWindowHash, which anchor_pending checks the next batch against. It
      stays right even if the newest local record was deleted (demo attack 2).
    - Otherwise the newest sealed record of this run, whose window will be
      anchored from the archive before the new run (hash_windows.chain_for_anchoring).
    - Nothing sealed in this run: the link this run started from carries over."""
    if anchored_last_hash and after_anchors == next_id:
        return vault_hash.from_bytes32(anchored_last_hash)
    records = [e for e in chain if isinstance(e, dict) and isinstance(e.get("window_id"), int)
               and not isinstance(e.get("window_id"), bool)]
    if records:
        newest = max(records, key=lambda e: e["window_id"])
        try:
            return chain_client.parse_hash(newest.get("window_hash"))
        except ValueError:
            pass            # a corrupted seal: anchoring will refuse this history anyway
    return hash_windows.run_start_hash(runs)


def _next_free_window_id(chain, after_anchors):
    """First window id that no earlier run has used, locally OR on-chain.
    Anchors cannot be removed from the blockchain, so a reused id would make
    an honest new window look TAMPERED and could never be anchored.
    hash_state.json also counts: it remembers ids whose records were deleted."""
    ids = [hash_windows.first_window_id(), after_anchors]
    ids += [e["window_id"] + 1 for e in chain if isinstance(e, dict) and isinstance(e.get("window_id"), int)]
    try:
        cached = state_io.read_json(STATE_FILE, default={}).get("next_window_id")
    except (ValueError, AttributeError):
        cached = None
    if isinstance(cached, int) and not isinstance(cached, bool):
        ids.append(cached)
    return max(ids)


def archive_and_reset():
    """Move the data folder contents (except KEEP_ON_RESET) into
    ARCHIVE_DIR/<UTC timestamp>/ and start a fresh, consistent vault: empty
    logs.txt, empty hash_chain.json and a hash_state.json at byte 0.

    Window ids do NOT restart at 0: the archived run's id range is recorded in
    archived_runs.json and new windows continue after it, so they never collide
    with anchors that are already on the blockchain. The hash chain does not
    restart either: the run's last window hash is recorded too
    ("last_window_hash") and the first new window links to it instead of to
    the genesis hash, so the new windows can be anchored as the next batch. The windows that were
    already TAMPERED/MISSING are recorded too, so the fresh vault does not keep
    reporting them, while any later change to the archive is still caught.
    Evidence is moved, never deleted. Returns {"archived_to": path}."""
    config.ensure_data_dir()
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    target = os.path.join(ARCHIVE_DIR, stamp)
    suffix = 1
    while os.path.exists(target):
        target = os.path.join(ARCHIVE_DIR, f"{stamp}-{suffix}")
        suffix += 1
    os.makedirs(target)
    after_anchors, anchored_last_hash = _anchored_tip()   # network calls: done before taking the locks
    # Problems the admins archive knowingly (e.g. the windows attacked in a demo).
    # Archived windows are still re-verified later; only a CHANGE is reported.
    known_problems = {str(w["window_id"]): w["status"] for w in vc.get_report()["windows"]
                      if w["status"] in (vc.TAMPERED, vc.MISSING)}

    # Same lock order everywhere that needs both: chain first, then log.
    with state_io.locked(CHAIN_FILE), state_io.locked(LOG_FILE):
        try:
            old_chain = state_io.read_json(CHAIN_FILE, default=[])
        except ValueError:          # a corrupt chain is archived as-is
            old_chain = []
        if not isinstance(old_chain, list):
            old_chain = []
        runs = hash_windows.load_archived_runs()
        first_id = hash_windows.first_window_id(runs)
        next_id = _next_free_window_id(old_chain, after_anchors)

        for name in _files_to_archive():
            _move(os.path.join(config.DATA_DIR, name), os.path.join(target, name))
        runs.append({
            "first_window_id": first_id,
            "next_window_id": next_id,
            "archived_to": os.path.relpath(target, config.DATA_DIR).replace(os.sep, "/"),
            "archived_at": hash_windows.utc_now_iso(),
            "known_problems": known_problems,
            "last_window_hash": _run_end_hash(old_chain, runs, next_id, after_anchors, anchored_last_hash),
        })
        state_io.write_json(hash_windows.ARCHIVED_RUNS_FILE, runs)
        state_io.write_text(LOG_FILE, "")
        state_io.write_json(CHAIN_FILE, [])
        state_io.write_json(STATE_FILE, {"last_position": 0, "next_window_id": next_id})
    return {"archived_to": target}


def reset_state():
    """DEPRECATED, does nothing. It used to wipe (later: archive) the live vault
    and was called by the old /api/simulate-attack whenever no window was
    INTACT, which offline is every time. A reset now happens only through the
    dual-custody "reset_demo" action (archive_and_reset)."""
    warnings.warn("live_demo.reset_state() no longer changes the vault; "
                  "use archive_and_reset() via the reset_demo approval", DeprecationWarning, stacklevel=2)


def seal_window(window_id=None, previous_hash=None, num_lines=5):
    """DEPRECATED, does nothing: an API must never add fabricated demo lines to
    the live vault. Returns the current last window hash (what the old callers
    passed on as previous_hash)."""
    warnings.warn("live_demo.seal_window() no longer writes demo lines; "
                  "use seal_demo_window() in the demo script only", DeprecationWarning, stacklevel=2)
    return hash_windows.get_last_hash(state_io.read_json(CHAIN_FILE, default=[]))


# ---- the scripted demo -----------------------------------------------------------

def rule(sep="=", n=70):
    print(sep * n)


def heading(title):
    print()
    rule()
    print(f" {title}")
    rule()


def anchor(client, reason):
    """Anchor all sealed windows if a chain is available. Returns True only if
    the chain was really used."""
    heading("Anchoring sealed windows on the blockchain")
    if client is None:
        print(f"  Blockchain NOT available: {reason}")
        print("  Windows are sealed locally only. They are NOT anchored.")
        return False
    try:
        result = client.anchor_pending(hash_windows.chain_for_anchoring(client.next_window_id()))
    except Exception as e:      # ChainError or a transport error
        print(f"  Anchoring FAILED: {chain_client.safe_message(e)}")
        return False
    anchored = result.get("anchored") or []
    print(f"  Anchored windows {anchored} in batch {result.get('batch_id')} (tx {result.get('tx_hash')})")
    return bool(anchored)


def print_statuses(label):
    heading(label)
    report = vc.get_report()
    chain = report["chain"]
    print("  Checked against: " + ("the on-chain anchors" if chain["connected"] else "local seals only"))
    if chain["reason"]:
        print(f"  (note: {chain['reason']})")
    for w in report["windows"]:
        print(f"  Window {w['window_id']}: {w['status']:<15} {w['reason']}")
    return {w["window_id"]: w for w in report["windows"]}


def attack_modify_line(window_id):
    heading(f"ATTACK 1: modifying one log line inside window {window_id}")
    result = tamper_window(window_id)
    print(f"  Changed line {result['line_index']} of window {window_id} "
          f"(appended '{TAMPER_MARKER.strip()}').")
    return result


def attack_delete_window(window_id):
    heading(f"ATTACK 2: deleting window {window_id}'s record to erase evidence")
    with state_io.locked(CHAIN_FILE):
        chain = state_io.read_json(CHAIN_FILE, default=[])
        state_io.write_json(CHAIN_FILE, [e for e in chain if e["window_id"] != window_id])
    print(f"  Window {window_id}'s record removed from hash_chain.json.")


def main():
    print()
    rule("#")
    print(" SENTINEL VAULT - LIVE ATTACK DEMONSTRATION")
    rule("#")
    print(f" Data folder: {config.DATA_DIR}")

    heading("STEP 0: archiving the previous vault and starting fresh")
    print(f"  Previous files moved to {archive_and_reset()['archived_to']} (nothing deleted).")

    client, reason = chain_client.get_client()

    heading("STEP 1: generating and sealing 3 log windows")
    sealed_ids = []
    for _ in range(3):
        entry = seal_demo_window(5)
        sealed_ids.append(entry["window_id"])
        print(f"  Window {entry['window_id']} sealed: {entry['num_lines']} lines, "
              f"hash {entry['window_hash'][:16]}...")
    first_id = sealed_ids[0]        # ids continue after earlier (archived) runs

    anchored = anchor(client, reason)

    baseline = print_statuses("STEP 2: baseline verification")
    attack_modify_line(first_id)
    after_edit = print_statuses("STEP 3: verification after attack 1 (modified line)")
    last_id = sealed_ids[-1]
    attack_delete_window(last_id)
    after_delete = print_statuses("STEP 4: verification after attack 2 (deleted window record)")

    # The summary is derived from what actually happened, not assumed.
    heading("DEMO COMPLETE - what was actually shown")
    print("  - Logs were sealed into hash-chained windows (hash version "
          f"{vault_hash.HASH_VERSION}).")
    if anchored:
        print("  - Each window's hash was anchored on the blockchain.")
    else:
        print("  - Windows were NOT anchored on a blockchain (it was not available).")
    print("  - Baseline: " + ", ".join(f"window {i} {w['status']}" for i, w in sorted(baseline.items())))

    edited = after_edit.get(first_id)
    if edited and edited["status"] == vc.TAMPERED:
        how = "the on-chain anchor" if edited["anchored"] else "its local seal (no on-chain anchor)"
        print(f"  - The modified line was caught: window {first_id} is TAMPERED, by comparison with {how}.")
    else:
        print("  - The modified line was NOT caught (unexpected; check the output above).")

    deleted = after_delete.get(last_id)
    if deleted and deleted["status"] == vc.MISSING:
        print(f"  - The deleted window {last_id} was caught as MISSING, because its on-chain")
        print("    anchor still exists even though the local record is gone.")
    else:
        print(f"  - The deleted window {last_id} was NOT detected: without an on-chain anchor,")
        print("    removing the newest window's record leaves no trace locally.")
        print("    This is exactly the gap that blockchain anchoring closes.")
    print()
    return 0


if __name__ == "__main__":
    sys.exit(main())

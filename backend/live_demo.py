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
blockchain README). Use a freshly deployed contract: window ids restart at 0
after a reset, so anchors from an earlier run would collide with new windows.

This module also provides tamper_window() and archive_and_reset(), used by the
API (/api/simulate-attack and the dual-custody "reset_demo" action).
"""
import os
import random
import shutil
import sys
import time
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

# Files that make up one "vault run" and are archived by archive_and_reset().
# API keys, the audit trail, pending approvals, push tokens and the contract
# deployment stay in place: moving them would lock admins out, break the
# audit chain that records this very reset, or lose the contract address.
VAULT_FILES = [LOG_FILE, CHAIN_FILE, STATE_FILE, config.CLOUD_SYNC_STATE_FILE]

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
        state_io.write_text(LOG_FILE, "".join(lines))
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


def archive_and_reset():
    """Move the vault files into ARCHIVE_DIR/<UTC timestamp>/ and start a fresh,
    consistent vault: empty logs.txt, empty hash_chain.json and a hash_state.json
    that starts at byte 0 / window 0, so new logs are sealed from the start.
    Evidence is moved, never deleted. Returns {"archived_to": path}."""
    config.ensure_data_dir()
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    target = os.path.join(ARCHIVE_DIR, stamp)
    suffix = 1
    while os.path.exists(target):
        target = os.path.join(ARCHIVE_DIR, f"{stamp}-{suffix}")
        suffix += 1
    os.makedirs(target)

    # Same lock order everywhere that needs both: chain first, then log.
    with state_io.locked(CHAIN_FILE), state_io.locked(LOG_FILE):
        for path in VAULT_FILES:
            if os.path.exists(path):
                _move(path, os.path.join(target, os.path.basename(path)))
        state_io.write_text(LOG_FILE, "")
        state_io.write_json(CHAIN_FILE, [])
        state_io.write_json(STATE_FILE, dict(hash_windows.EMPTY_STATE))
    return {"archived_to": target}


def reset_state():
    """Old name kept for old callers. It now archives instead of deleting."""
    return archive_and_reset()


def seal_window(window_id=None, previous_hash=None, num_lines=5):
    """Old signature kept for old callers. window_id and previous_hash are
    ignored: the sealer takes them from hash_chain.json. Returns the new hash."""
    return seal_demo_window(num_lines)["window_hash"]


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
        result = client.anchor_pending(state_io.read_json(CHAIN_FILE, default=[]))
    except Exception as e:      # ChainError or a transport error
        print(f"  Anchoring FAILED: {e}")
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
    if client is not None:
        try:
            if client.anchored_batches():
                print("  WARNING: this contract already holds anchors from an earlier run.")
                print("  Window ids restart at 0, so those anchors will collide with the new")
                print("  windows. Redeploy the contract (or restart the node) for a clean demo.")
        except Exception as e:
            print(f"  (could not list existing anchors: {e})")

    heading("STEP 1: generating and sealing 3 log windows")
    for _ in range(3):
        entry = seal_demo_window(5)
        print(f"  Window {entry['window_id']} sealed: {entry['num_lines']} lines, "
              f"hash {entry['window_hash'][:16]}...")

    anchored = anchor(client, reason)

    baseline = print_statuses("STEP 2: baseline verification")
    attack_modify_line(0)
    after_edit = print_statuses("STEP 3: verification after attack 1 (modified line)")
    last_id = max(after_edit)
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

    edited = after_edit.get(0)
    if edited and edited["status"] == vc.TAMPERED:
        how = "the on-chain anchor" if edited["anchored"] else "its local seal (no on-chain anchor)"
        print(f"  - The modified line was caught: window 0 is TAMPERED, by comparison with {how}.")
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

"""
Anchor every sealed window that is not on chain yet, as ONE Merkle batch.

    python blockchain/anchor_to_chain.py         # from any directory

After a reset (reset_demo), windows of the archived run that were never
anchored are anchored first, from their archive folder: the contract only
accepts window ids in order, and the new run's first window links to the
archived run's last window hash.

Refuses (exit code 1, nothing anchored) when
  - a pending window's log lines no longer match its seal (we must not make
    tampered evidence permanent), or
  - the local chain conflicts with what is already anchored (a sealed hash was
    rewritten, windows are missing, or the chain was forked/reset).
Exit code 2 means the chain or contract is not reachable.
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "backend"))

import chain_client  # noqa: E402
import hash_windows  # noqa: E402
import local_chain  # noqa: E402
from chain_client import ChainError  # noqa: E402


def check_pending_against_logs(entries, next_window_id, log_lines=None):
    """Window ids >= next_window_id whose logs do not reproduce their seal.
    log_lines: the lines `entries` were sealed from (default: logs.txt)."""
    pending = [e for e in entries if int(e["window_id"]) >= next_window_id]
    lines = local_chain.read_log_lines() if log_lines is None else log_lines
    recomputed = local_chain.recompute_hashes(entries, lines)
    sealed = local_chain.sealed_hashes(pending)
    return [w for w, h in sealed.items() if recomputed.get(w) != h]


def archived_pending(next_window_id):
    """(records of archived runs that were never anchored, ids among them whose
    logs in the archive folder no longer reproduce their seal)."""
    entries, bad = [], []
    for item in hash_windows.archived_runs_to_anchor(next_window_id):
        entries += hash_windows.unanchored_archived_entries(item, next_window_id)
        chain = sorted((e for e in item["chain"] if isinstance(e, dict) and isinstance(e.get("window_id"), int)),
                       key=lambda e: e["window_id"])
        lines = local_chain.read_log_lines(os.path.join(item["folder"], "logs.txt"))
        bad += check_pending_against_logs(chain, next_window_id, lines)
    return entries, bad


def main():
    client, reason = chain_client.get_client()
    if client is None:
        print(f"ERROR: {reason}")
        return 2
    try:
        next_id = client.next_window_id()
        entries = local_chain.load_entries()
        archived, bad_archived = archived_pending(next_id)
    except (ValueError, ChainError) as e:
        print(f"ERROR: {e}")
        return 1
    if not entries and not archived:
        print("Nothing to anchor: hash_chain.json has no windows yet.")
        return 0

    try:
        bad = bad_archived + check_pending_against_logs(entries, next_id)
        if bad:
            print(f"REFUSED: the log lines of window(s) {bad} no longer match their seal; "
                  "run blockchain/verify_onchain.py and investigate before anchoring.")
            return 1
        result = client.anchor_pending(archived + entries)
    except ChainError as e:
        print(f"REFUSED: {e}")
        return 1

    if not result["anchored"]:
        print(f"Nothing to anchor: all {len(entries)} local window(s) are already on chain.")
        return 0
    ids = result["anchored"]
    print(f"Anchored windows {ids[0]}..{ids[-1]} ({len(ids)} window(s)) as batch {result['batch_id']}")
    print(f"  contract {client.address} on chain {client.chain_id}")
    print(f"  tx {result['tx_hash']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

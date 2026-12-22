"""
Anchor every sealed window that is not on chain yet, as ONE Merkle batch.

    python blockchain/anchor_to_chain.py         # from any directory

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
import local_chain  # noqa: E402
from chain_client import ChainError  # noqa: E402


def check_pending_against_logs(entries, next_window_id):
    """Window ids >= next_window_id whose logs do not reproduce their seal."""
    pending = [e for e in entries if int(e["window_id"]) >= next_window_id]
    recomputed = local_chain.recompute_hashes(entries, local_chain.read_log_lines())
    sealed = local_chain.sealed_hashes(pending)
    return [w for w, h in sealed.items() if recomputed.get(w) != h]


def main():
    client, reason = chain_client.get_client()
    if client is None:
        print(f"ERROR: {reason}")
        return 2
    try:
        entries = local_chain.load_entries()
    except ValueError as e:
        print(f"ERROR: {e}")
        return 1
    if not entries:
        print("Nothing to anchor: hash_chain.json has no windows yet.")
        return 0

    try:
        bad = check_pending_against_logs(entries, client.next_window_id())
        if bad:
            print(f"REFUSED: the log lines of window(s) {bad} no longer match their seal; "
                  "run blockchain/verify_onchain.py and investigate before anchoring.")
            return 1
        result = client.anchor_pending(entries)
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

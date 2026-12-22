"""
Check the local evidence against the on-chain anchors.

    python blockchain/verify_onchain.py          # from any directory

For every window it compares two things with the anchored hash:
  1. the hash recomputed from logs.txt (catches edited, added or removed lines)
  2. the sealed hash in hash_chain.json (catches a rewritten seal)
and it lists anchored windows whose local record was deleted. The window list
comes from the contract, not from the local file, so deleting a record cannot
hide it. Hashing is done only by backend/vault_hash.py (via local_chain.py).

Exit codes: 0 all anchored windows match, 1 tampering found, 2 chain unavailable.
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "backend"))

import chain_client  # noqa: E402
import local_chain  # noqa: E402
from chain_client import MATCH, MISMATCH, MISSING_LOCALLY, NOT_ON_CHAIN  # noqa: E402


def short(h):
    return (h[:16] + "...") if h else "-"


def verify(client, entries, log_lines):
    """[(window_id, state, detail)] sorted by window id, where state is one of the
    chain_client states. A window is MATCH only if both its logs and its seal match."""
    recomputed = local_chain.recompute_hashes(entries, log_lines)
    sealed = local_chain.sealed_hashes(entries)
    from_logs = client.check_windows(recomputed)
    from_seals = client.check_windows(sealed)

    rows = []
    for w in sorted(from_logs):
        logs, seal = from_logs[w], from_seals[w]
        anchored = logs["anchored_hash"] or seal["anchored_hash"]
        batch = logs["batch_id"]
        if w not in sealed:
            rows.append((w, MISSING_LOCALLY, f"anchored in batch {batch}, but its record was deleted "
                                             f"from hash_chain.json (anchored {short(anchored)})"))
        elif logs["state"] == NOT_ON_CHAIN:
            if recomputed[w] == sealed[w]:
                rows.append((w, NOT_ON_CHAIN, "not anchored yet; logs match the local seal"))
            else:
                rows.append((w, MISMATCH, "not anchored yet, and the logs no longer match the local seal "
                                          f"(seal {short(sealed[w])}, logs {short(recomputed[w])})"))
        elif logs["state"] == MISSING_LOCALLY:
            rows.append((w, MISSING_LOCALLY, f"anchored in batch {batch}, but its log lines are missing"))
        elif logs["state"] == MATCH and seal["state"] == MATCH:
            rows.append((w, MATCH, f"batch {batch}, {short(anchored)}"))
        else:
            problems = []
            if logs["state"] != MATCH:
                problems.append(f"log lines changed (logs {short(recomputed[w])})")
            if seal["state"] != MATCH:
                problems.append(f"sealed hash rewritten (seal {short(sealed[w])})")
            rows.append((w, MISMATCH, f"batch {batch}, anchored {short(anchored)}: " + "; ".join(problems)))
    return rows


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
    rows = verify(client, entries, local_chain.read_log_lines())
    if not rows:
        print("No windows sealed or anchored yet.")
        return 0

    print(f"Contract {client.address} on chain {client.chain_id}; "
          f"{client.next_window_id()} window(s) anchored, {len(entries)} sealed locally.\n")
    for w, state, detail in rows:
        print(f"Window {w:>4}: {state:<15} {detail}")

    counts = {}
    for _, state, _ in rows:
        counts[state] = counts.get(state, 0) + 1
    print("\nSummary: " + ", ".join(f"{n} {s}" for s, n in sorted(counts.items())))
    return 1 if counts.get(MISMATCH) or counts.get(MISSING_LOCALLY) else 0


if __name__ == "__main__":
    sys.exit(main())

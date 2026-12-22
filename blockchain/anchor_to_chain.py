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
import config  # noqa: E402
import hash_windows  # noqa: E402
import state_io  # noqa: E402
import verification_core  # noqa: E402
from chain_client import ChainError  # noqa: E402


def load_chain(path=None):
    """The window records of hash_chain.json (or of the file at `path`), in file order."""
    path = path or config.CHAIN_FILE
    entries = state_io.read_json(path, default=[])
    if not isinstance(entries, list):
        raise ValueError(f"{path} should contain a JSON list of windows")
    return entries


def tampered_pending(chain, next_window_id, log_lines):
    """Ids >= next_window_id of the records in `chain` whose log lines (from
    `log_lines`, the file `chain` was sealed from) no longer reproduce their
    seal, or that are malformed. The same recomputation as the verifier."""
    return [w.window_id for w in verification_core.recompute_local(chain, log_lines)
            if w.window_id >= next_window_id
            and (w.error or w.problem or w.recomputed != w.entry.get("window_hash"))]


def archived_pending(next_window_id):
    """(records of archived runs that were never anchored, ids among them whose
    logs in the archive folder no longer reproduce their seal)."""
    entries, bad = [], []
    for item in hash_windows.archived_runs_to_anchor(next_window_id):
        entries += hash_windows.unanchored_archived_entries(item, next_window_id)
        lines = verification_core.read_log_lines(os.path.join(item["folder"], "logs.txt"))
        bad += tampered_pending(item["chain"], next_window_id, lines)
    return entries, bad


def main():
    client, reason = chain_client.get_client()
    if client is None:
        print(f"ERROR: {reason}")
        return 2
    try:
        next_id = client.next_window_id()
        entries = load_chain()
        archived, bad_archived = archived_pending(next_id)
    except (ValueError, ChainError) as e:
        print(f"ERROR: {e}")
        return 1
    if not entries and not archived:
        print("Nothing to anchor: hash_chain.json has no windows yet.")
        return 0

    try:
        bad = bad_archived + tampered_pending(entries, next_id, verification_core.read_log_lines())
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

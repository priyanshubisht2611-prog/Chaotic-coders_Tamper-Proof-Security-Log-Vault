"""
Check the local evidence against the on-chain anchors.

    python blockchain/verify_onchain.py          # from any directory

This prints verification_core.get_report(), the same report as
backend/verify.py and /api/status, so the scripts and the dashboard can never
disagree. For every anchored window it compares the hash recomputed from
logs.txt and the sealed hash in hash_chain.json with the anchor; anchored
windows whose local record was deleted are listed too (the window list comes
from the contract, not from the local file), and windows of runs archived by
reset_demo are re-verified from their archive folder.

The difference from backend/verify.py: this script needs the chain. Without
it, verify.py still checks the local seals; this script stops with exit 2.

Exit codes: 0 nothing TAMPERED or MISSING, 1 tampering found (or a local state
file is unreadable), 2 chain unavailable.
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "backend"))

import verification_core  # noqa: E402
import verify  # noqa: E402  (backend/verify.py)


def main():
    report = verification_core.get_report()
    if not report["chain"]["connected"]:
        print(f"ERROR: the chain is not available: {report['chain']['reason']}")
        return 2
    print("\n".join(verify.format_report(report)))
    return verify.exit_code(report)


if __name__ == "__main__":
    sys.exit(main())

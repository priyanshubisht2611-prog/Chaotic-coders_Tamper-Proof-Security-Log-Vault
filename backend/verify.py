"""
Command-line tamper check.

A thin wrapper around verification_core.get_report(), so the CLI, the API and
the dashboard can never disagree (the old copy of the hash code here reported
TAMPERED for untouched logs).

Run:  python backend/verify.py
Exit code: 0 if nothing is TAMPERED or MISSING, 1 otherwise (also 1 when a state
file is unreadable). Usable in scripts and CI.
"""
import sys

import verification_core

BAD_STATUSES = (verification_core.TAMPERED, verification_core.MISSING)


def _short(h):
    return (h[:16] + "...") if h else "-"


def format_report(report):
    """The report as a printable table (list of lines)."""
    chain = report["chain"]
    out = []
    if chain["connected"]:
        out.append(f"Blockchain: connected (chain id {chain['chain_id']}, contract {chain['address']})")
    else:
        out.append("Blockchain: NOT connected - windows checked against local seals only")
    if chain["reason"]:
        out.append(f"Note: {chain['reason']}")

    windows = report["windows"]
    if not windows:
        out.append("No windows have been sealed yet. Run hash_windows.py first.")
        return out

    out.append("")
    out.append(f"{'Window':>6}  {'Status':<15} {'Sealed':<19} {'Recomputed':<19} Reason")
    for w in windows:
        out.append(f"{w['window_id']:>6}  {w['status']:<15} {_short(w['sealed_hash']):<19} "
                   f"{_short(w['recomputed_hash']):<19} {w['reason']}")
    s = report["summary"]
    out.append("")
    out.append(f"Total {s['total']}: {s['intact']} intact, {s['pending_anchor']} pending anchor, "
               f"{s['tampered']} tampered, {s['missing']} missing")
    return out


def exit_code(report):
    """1 if a window is TAMPERED or MISSING or a state file is unreadable, else 0."""
    bad = [w for w in report["windows"] if w["status"] in BAD_STATUSES]
    unreadable = verification_core.LOCAL_VAULT_ERROR in (report["chain"]["reason"] or "")
    return 1 if bad or unreadable else 0


def main():
    report = verification_core.get_report()
    print("\n".join(format_report(report)))
    return exit_code(report)


if __name__ == "__main__":
    sys.exit(main())

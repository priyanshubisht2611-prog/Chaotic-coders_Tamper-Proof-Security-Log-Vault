"""Regenerate the demo hash chain used by frontend/src/data/mockLogs.ts.

Why: demo mode should show hashes that follow the real design (each window's
SHA-256 covers the previous window's hash), not arbitrary well-known values.
The hashes come from backend/vault_hash.window_hash, the single definition
the backend uses, over a small set of made-up demo log lines.

Usage (from the repository root):
    python frontend/scripts/generate_mock_chain.py
Paste the printed array into DEMO_CHAIN in src/data/mockLogs.ts.
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "backend"))
from vault_hash import GENESIS_HASH, window_hash  # noqa: E402

USERS = ["alice", "bob", "carol", "dave_admin", "eva", "mallory"]
EVENTS = ["AUTH_SUCCESS", "FILE_ACCESS", "SESSION_START", "HEARTBEAT"]


def demo_lines(window_id):
    """Four deterministic, obviously fake log lines for one hourly window."""
    hour = f"{window_id:02d}"
    return [
        f"2026-12-22T{hour}:{minute:02d}:00Z INFO user={USERS[(window_id + i) % len(USERS)]} "
        f"event={EVENTS[(window_id + i) % len(EVENTS)]}"
        for i, minute in enumerate((5, 20, 35, 50))
    ]


def main():
    prev = GENESIS_HASH
    print("[")
    for window_id in range(12):
        lines = demo_lines(window_id)
        h = window_hash(prev, lines)
        print(f"  {{ id: {window_id}, numLines: {len(lines)}, hash: '{h}' }},")
        prev = h
    print("]")


if __name__ == "__main__":
    main()

"""
blockchain/anchor_to_chain.py and blockchain/verify_onchain.py against an
in-memory FakeChain (no node needed). Both scripts must judge the same files
exactly like the sealer and verification_core: same line splitting, same
positions, same handling of archived runs.
"""
import os
import sys

from test_core_support import FakeChain, seal, vault  # noqa: F401  (sets sys.path)

BLOCKCHAIN_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
                              "blockchain")
if BLOCKCHAIN_DIR not in sys.path:
    sys.path.insert(0, BLOCKCHAIN_DIR)

import anchor_to_chain  # noqa: E402
import verify_onchain  # noqa: E402


def append_bytes(v, data):
    with open(v.config.LOG_FILE, "ab") as f:
        f.write(data)


def test_lone_cr_crlf_and_invalid_utf8_are_hashed_like_the_sealer(vault, capsys):
    """Regression: the scripts read logs.txt as text (universal newlines,
    strict UTF-8). A lone \\r split a line in two, so an honest window was
    refused and reported as changed; a non-UTF-8 byte crashed both scripts."""
    append_bytes(vault, b"agent=curl\r/7.1 ok\n" b"crlf line\r\n")
    assert vault.hash_windows.seal_once()["num_lines"] == 2
    append_bytes(vault, b"user=caf\xe9 login\n")
    assert vault.hash_windows.seal_once()["num_lines"] == 1
    vault.use_chain(FakeChain())

    assert anchor_to_chain.main() == 0
    assert "Anchored windows 0..1" in capsys.readouterr().out
    assert verify_onchain.main() == 0
    out = capsys.readouterr().out
    assert "Total 2: 2 intact" in out


def test_verify_onchain_after_a_reset_is_clean(vault, capsys):
    """Regression: verify_onchain only read the current hash_chain.json, so after
    reset_demo every anchored window of the archived run was 'deleted'."""
    fake = vault.use_chain(FakeChain())
    seal(vault, "run1 a")
    seal(vault, "run1 b")
    assert vault.hash_windows.anchor_new_windows() == "anchored windows [0, 1] in batch 0"
    vault.live_demo.archive_and_reset()
    seal(vault, "run2 c")
    assert vault.hash_windows.anchor_new_windows() == "anchored windows [2] in batch 1"
    assert sorted(fake.anchors) == [0, 1, 2]

    capsys.readouterr()
    assert verify_onchain.main() == 0
    assert "Total 1: 1 intact" in capsys.readouterr().out
    assert vault.verify.main() == 0


def test_a_line_inserted_between_two_windows_is_reported(vault, capsys):
    """The old re-synchronising recompute found every window's seal at a shifted
    offset, so a forged line BETWEEN two windows was reported by nobody."""
    vault.use_chain(FakeChain())
    seal(vault, "w0 a", "w0 b")
    seal(vault, "w1 a", "w1 b")
    assert vault.hash_windows.anchor_new_windows() == "anchored windows [0, 1] in batch 0"
    with open(vault.config.LOG_FILE, "rb") as f:
        lines = f.read().split(b"\n")
    lines.insert(2, b"FORGED admin login ok")
    with open(vault.config.LOG_FILE, "wb") as f:
        f.write(b"\n".join(lines))

    capsys.readouterr()
    assert verify_onchain.main() == 1
    assert vault.statuses() == [(0, "INTACT"), (1, "TAMPERED")]


def test_anchor_to_chain_refuses_a_pending_window_whose_lines_changed(vault, capsys):
    vault.use_chain(FakeChain())
    seal(vault, "w0 a", "w0 b")
    with open(vault.config.LOG_FILE, "rb") as f:
        data = f.read()
    with open(vault.config.LOG_FILE, "wb") as f:
        f.write(data.replace(b"w0 b", b"w0 B"))
    assert anchor_to_chain.main() == 1
    assert "REFUSED: the log lines of window(s) [0]" in capsys.readouterr().out


def test_verify_onchain_needs_the_chain(vault, capsys):
    seal(vault, "w0")                       # the vault fixture is offline by default
    assert verify_onchain.main() == 2
    assert "ERROR: the chain is not available" in capsys.readouterr().out

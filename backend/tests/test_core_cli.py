"""
The command-line entry points: verify.py, hash_windows.py, live_demo.py, log_generator.py.
Items: verify-py-false-tamper, verify-cli-false-positives, live-demo-misreports,
window-seconds-test-value (--once), simulate-attack-wipes-vault (demo never deletes).
"""
import os

from test_core_support import read_chain, seal, vault  # noqa: F401  (sets sys.path)


def three_windows(v):
    for w in range(3):
        seal(v, *(f"[2026-12-22 09:0{w}:0{i}] FILE_ACCESS user=u{i} ip=10.0.0.{i}" for i in range(5)))


# ---- verify.py -------------------------------------------------------------------------

def test_verify_cli_untouched_logs_offline_are_pending_and_exit_0(vault, capsys):
    """Regression: the old verify.py printed TAMPERED for every untouched window."""
    three_windows(vault)
    assert vault.verify.main() == 0
    out = capsys.readouterr().out
    assert "TAMPERED" not in out
    assert out.count("PENDING_ANCHOR") == 3
    assert "NOT connected" in out


def test_verify_cli_untouched_logs_with_chain_are_intact(vault, capsys):
    three_windows(vault)
    vault.use_chain().anchor_pending(read_chain(vault))
    assert vault.verify.main() == 0
    out = capsys.readouterr().out
    assert out.count("INTACT") >= 3 and "TAMPERED" not in out


def test_verify_cli_exit_1_on_tamper(vault, capsys):
    three_windows(vault)
    vault.live_demo.tamper_window(1)
    assert vault.verify.main() == 1
    assert "TAMPERED" in capsys.readouterr().out


def test_verify_cli_exit_1_on_missing(vault, capsys):
    three_windows(vault)
    vault.use_chain().anchor_pending(read_chain(vault))
    vault.live_demo.attack_delete_window(2)
    capsys.readouterr()
    assert vault.verify.main() == 1
    assert "MISSING" in capsys.readouterr().out


def test_verify_cli_exit_1_on_corrupt_state(vault, capsys):
    three_windows(vault)
    with open(vault.config.CHAIN_FILE, "w") as f:
        f.write("{oops")
    assert vault.verify.main() == 1
    assert "unreadable" in capsys.readouterr().out


def test_verify_cli_empty_vault(vault, capsys):
    assert vault.verify.main() == 0
    assert "No windows have been sealed yet" in capsys.readouterr().out


# ---- hash_windows.py ---------------------------------------------------------------------

def test_hash_windows_once_seals_and_reports_offline(vault, capsys):
    vault.add_lines("a", "b")
    assert vault.hash_windows.main(["--once"]) == 0
    out = capsys.readouterr().out
    assert "2 lines sealed" in out and "not anchored (chain offline" in out
    assert len(read_chain(vault)) == 1


def test_hash_windows_once_anchors_with_chain(vault, capsys):
    fake = vault.use_chain()
    vault.add_lines("a", "b")
    vault.hash_windows.main(["--once"])
    assert "anchored windows [0]" in capsys.readouterr().out
    assert 0 in fake.anchors
    assert vault.statuses() == [(0, "INTACT")]


# ---- log_generator.py ---------------------------------------------------------------------

def test_log_generator_count_writes_complete_lines(vault):
    vault.log_generator.main(["--count", "5", "--delay", "0", "0"])
    with open(vault.config.LOG_FILE, encoding="utf-8") as f:
        text = f.read()
    assert text.endswith("\n") and len(text.splitlines()) == 5


# ---- live_demo.py ------------------------------------------------------------------------

def test_live_demo_offline_is_honest(vault, capsys):
    assert vault.live_demo.main() == 0
    out = capsys.readouterr().out
    assert "NOT anchored" in out
    assert "Each window's hash was anchored on the blockchain" not in out
    assert "caught as MISSING" not in out
    assert "window 0 is TAMPERED, by comparison with its local seal" in out
    assert "deleted window 2 was NOT detected" in out


def test_live_demo_with_chain_catches_both_attacks(vault, capsys):
    vault.use_chain()
    assert vault.live_demo.main() == 0
    out = capsys.readouterr().out
    assert "Each window's hash was anchored on the blockchain." in out
    assert "window 0 is TAMPERED, by comparison with the on-chain anchor" in out
    assert "deleted window 2 was caught as MISSING" in out


def test_live_demo_archives_previous_vault_instead_of_deleting(vault, capsys):
    seal(vault, "precious evidence")
    vault.live_demo.main()
    archives = os.listdir(vault.config.ARCHIVE_DIR)
    assert len(archives) == 1
    with open(os.path.join(vault.config.ARCHIVE_DIR, archives[0], "logs.txt"), encoding="utf-8") as f:
        assert f.read() == "precious evidence\n"


def test_live_demo_twice_on_the_same_chain(vault, capsys):
    """Ids continue after the demo's reset, so a second run on the same contract
    is clean too (it used to collide with the first run's anchors)."""
    vault.use_chain()
    vault.live_demo.main()
    capsys.readouterr()
    assert vault.live_demo.main() == 0
    out = capsys.readouterr().out
    assert "Baseline: window 3 INTACT, window 4 INTACT, window 5 INTACT" in out
    assert "window 3 is TAMPERED, by comparison with the on-chain anchor" in out
    assert "deleted window 5 was caught as MISSING" in out


def test_verify_exits_2_when_a_configured_chain_is_unavailable(vault, capsys):
    """Review finding: with deployment.json present but the chain unreachable,
    verify.py fell back to local seals and exited 0, so deleted anchored
    windows went unreported."""
    seal(vault, "w0")
    with open(vault.config.DEPLOYMENT_FILE, "w") as f:
        f.write('{"address": "0x5fbdb2315678afecb367f032d93f642f64180aa3", "chain_id": 31337}')
    assert vault.verify.main() == 2
    assert "Contract configured but unavailable, anchors NOT checked" in capsys.readouterr().out

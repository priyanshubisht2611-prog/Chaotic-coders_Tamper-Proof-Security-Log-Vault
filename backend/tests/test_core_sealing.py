"""
Sealing, hashing, state files, reset and concurrency.
Items: hash-encoding-ambiguity, window-seconds-test-value, cwd-dependent-paths,
hash-state-desync-after-reset, json-state-race-conditions, simulate-attack-wipes-vault.
"""
import os
import re
import threading

import pytest

from test_core_support import read_chain, reload_core, seal, vault  # noqa: F401  (sets sys.path)

import state_io  # noqa: E402
import vault_hash  # noqa: E402


# ---- the hash itself -----------------------------------------------------------------

def test_moving_text_across_a_line_boundary_changes_the_hash():
    prev = vault_hash.GENESIS_HASH
    assert vault_hash.window_hash(prev, ["ab\n", "c\n"]) != vault_hash.window_hash(prev, ["a\n", "bc\n"])
    # v1 (legacy) had exactly this collision; it is kept only to verify old chains.
    assert vault_hash.window_hash(prev, ["ab", "c"], 1) == vault_hash.window_hash(prev, ["a", "bc"], 1)


def test_whitespace_inside_a_line_is_evidence():
    prev = vault_hash.GENESIS_HASH
    assert vault_hash.window_hash(prev, ["  x\n"]) != vault_hash.window_hash(prev, ["x\n"])
    assert vault_hash.window_hash(prev, ["x\r\n"]) == vault_hash.window_hash(prev, ["x\n"])


def test_split_log_lines_only_splits_on_newline():
    data = "one\u2028still one\nsecond\npartial".encode("utf-8")
    assert vault_hash.split_log_lines(data) == ["one\u2028still one\n", "second\n", "partial"]


# ---- sealing ----------------------------------------------------------------------

def test_seal_writes_v2_entry_with_iso_utc_timestamp(vault):
    entry = seal(vault, "line a", "line b")
    assert entry["hash_version"] == 2
    assert re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", entry["timestamp"])
    assert entry["window_hash"] == vault_hash.window_hash(vault_hash.GENESIS_HASH, ["line a", "line b"])
    assert read_chain(vault) == [entry]
    second = seal(vault, "line c")
    assert second["window_id"] == 1 and second["previous_hash"] == entry["window_hash"]


def test_nothing_new_seals_nothing(vault):
    seal(vault, "only line")
    assert vault.hash_windows.seal_once() is None
    assert len(read_chain(vault)) == 1


def test_half_written_line_is_not_sealed_until_complete(vault):
    vault.add_lines("complete line")
    with open(vault.config.LOG_FILE, "a", encoding="utf-8", newline="\n") as f:
        f.write("half of a li")                        # writer has not finished yet
    entry = vault.hash_windows.seal_once()
    assert entry["num_lines"] == 1 and entry["lines"] == ["complete line"]
    assert vault.hash_windows.seal_once() is None      # the partial line is still waiting
    with open(vault.config.LOG_FILE, "a", encoding="utf-8", newline="\n") as f:
        f.write("ne\n")
    entry = vault.hash_windows.seal_once()
    assert entry["lines"] == ["half of a line"]
    assert vault.statuses() == [(0, "PENDING_ANCHOR"), (1, "PENDING_ANCHOR")]


def test_stale_state_after_reset_does_not_skip_new_logs(vault):
    """hash_state.json left over from an earlier run (the old reset bug)."""
    state_io.write_json(vault.config.STATE_FILE, {"last_position": 10000, "next_window_id": 7})
    entry = seal(vault, "first line after reset")
    assert entry["window_id"] == 0 and entry["lines"] == ["first line after reset"]
    assert state_io.read_json(vault.config.STATE_FILE)["next_window_id"] == 1


def test_edited_line_length_does_not_confuse_the_sealer(vault):
    """Byte offsets shift when a line is edited; sealing is based on line counts."""
    seal(vault, "short", "lines")
    vault.live_demo.tamper_window(0)                   # makes a line longer
    entry = seal(vault, "new line")
    assert entry["lines"] == ["new line"]


def test_archive_and_reset_moves_evidence_and_restarts_ids(vault):
    seal(vault, "old 1", "old 2")
    seal(vault, "old 3")
    result = vault.live_demo.archive_and_reset()
    archived = result["archived_to"]
    assert os.path.dirname(archived) == vault.config.ARCHIVE_DIR
    with open(os.path.join(archived, "logs.txt"), encoding="utf-8") as f:
        assert f.read() == "old 1\nold 2\nold 3\n"      # nothing was deleted
    assert len(state_io.read_json(os.path.join(archived, "hash_chain.json"))) == 2
    assert read_chain(vault) == []
    assert state_io.read_json(vault.config.STATE_FILE) == {"last_position": 0, "next_window_id": 0}

    entry = seal(vault, "new run")
    assert entry["window_id"] == 0 and entry["previous_hash"] == vault_hash.GENESIS_HASH
    assert vault.statuses() == [(0, "PENDING_ANCHOR")]


def test_archive_keeps_credentials_and_audit_trail(vault):
    seal(vault, "x")
    for name in ("api_keys.json", "audit_log.jsonl"):
        with open(os.path.join(vault.data_dir, name), "w") as f:
            f.write("{}\n")
    vault.live_demo.archive_and_reset()
    assert os.path.exists(os.path.join(vault.data_dir, "api_keys.json"))
    assert os.path.exists(os.path.join(vault.data_dir, "audit_log.jsonl"))


def test_two_resets_in_the_same_instant_get_separate_folders(vault):
    a = vault.live_demo.archive_and_reset()["archived_to"]
    b = vault.live_demo.archive_and_reset()["archived_to"]
    assert a != b and os.path.isdir(a) and os.path.isdir(b)


# ---- tamper_window ----------------------------------------------------------------

def test_tamper_window_changes_one_line_and_never_deletes(vault):
    for w in range(3):
        seal(vault, *(f"w{w} line {i}" for i in range(4)))
    with open(vault.config.LOG_FILE, encoding="utf-8") as f:
        before = f.readlines()
    result = vault.live_demo.tamper_window()           # offline: newest PENDING_ANCHOR window
    assert result == {"window_id": 2, "line_index": 2}
    with open(vault.config.LOG_FILE, encoding="utf-8") as f:
        after = f.readlines()
    assert len(after) == len(before)
    assert [i for i, (a, b) in enumerate(zip(before, after)) if a != b] == [8 + 2]
    assert vault.statuses() == [(0, "PENDING_ANCHOR"), (1, "PENDING_ANCHOR"), (2, "TAMPERED")]


def test_tamper_window_prefers_newest_intact_with_chain(vault):
    for w in range(3):
        seal(vault, f"w{w} a", f"w{w} b")
    vault.use_chain().anchor_pending(read_chain(vault)[:2])   # window 2 stays pending
    assert vault.live_demo.tamper_window()["window_id"] == 1


def test_tamper_window_explicit_id(vault):
    seal(vault, "a", "b", "c")
    seal(vault, "d")
    assert vault.live_demo.tamper_window(0) == {"window_id": 0, "line_index": 1}


def test_tamper_window_raises_when_nothing_to_tamper(vault):
    with pytest.raises(ValueError):
        vault.live_demo.tamper_window()
    seal(vault, "a")
    vault.live_demo.tamper_window()                    # now TAMPERED: no candidate left
    with pytest.raises(ValueError):
        vault.live_demo.tamper_window()
    with pytest.raises(ValueError):
        vault.live_demo.tamper_window(99)


# ---- configuration and paths ---------------------------------------------------------

def test_window_seconds_comes_from_env(vault, monkeypatch):
    monkeypatch.setenv("SENTINEL_WINDOW_SECONDS", "45")
    mods = reload_core()
    try:
        assert mods["hash_windows"].WINDOW_SECONDS == 45
        assert mods["verification_core"].get_report()["window_seconds"] == 45
    finally:
        monkeypatch.delenv("SENTINEL_WINDOW_SECONDS")
        reload_core()


def test_no_hardcoded_test_window_value():
    import hash_windows
    with open(hash_windows.__file__, encoding="utf-8") as f:
        source = f.read()
    assert "WINDOW_SECONDS = 30" not in source


def test_paths_do_not_depend_on_cwd(vault, tmp_path, monkeypatch):
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    monkeypatch.chdir(elsewhere)
    seal(vault, "from another folder")
    assert os.listdir(elsewhere) == []
    assert os.path.exists(os.path.join(vault.data_dir, "hash_chain.json"))
    for module in (vault.hash_windows, vault.verification_core, vault.live_demo, vault.log_generator):
        assert os.path.dirname(module.LOG_FILE) == vault.data_dir


# ---- concurrency ---------------------------------------------------------------------

def test_concurrent_appends_do_not_corrupt_lines(vault):
    def writer(n):
        for i in range(50):
            state_io.append_line(vault.config.LOG_FILE, f"writer={n} seq={i} " + "x" * 200)

    threads = [threading.Thread(target=writer, args=(n,)) for n in range(6)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    with open(vault.config.LOG_FILE, encoding="utf-8") as f:
        lines = f.read().split("\n")
    assert lines[-1] == ""
    lines = lines[:-1]
    assert len(lines) == 300
    assert all(re.fullmatch(r"writer=\d seq=\d+ x{200}", l) for l in lines)


def test_sealing_while_logs_are_written_seals_every_line_once(vault):
    stop = threading.Event()

    def generator():
        vault.log_generator.write_lines(120, 0, 0)

    def sealer():
        while not stop.is_set():
            vault.hash_windows.seal_once()

    gen = threading.Thread(target=generator)
    sealers = [threading.Thread(target=sealer) for _ in range(2)]
    for t in sealers + [gen]:
        t.start()
    gen.join()
    stop.set()
    for t in sealers:
        t.join()
    vault.hash_windows.seal_once()

    chain = read_chain(vault)
    assert sum(e["num_lines"] for e in chain) == 120
    assert [e["window_id"] for e in chain] == list(range(len(chain)))
    assert all(s == "PENDING_ANCHOR" for _, s in vault.statuses())

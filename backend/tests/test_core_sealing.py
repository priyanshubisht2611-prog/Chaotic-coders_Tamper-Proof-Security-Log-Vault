"""
Sealing, hashing, state files, reset and concurrency.
Items: hash-encoding-ambiguity, window-seconds-test-value, cwd-dependent-paths,
hash-state-desync-after-reset, json-state-race-conditions, simulate-attack-wipes-vault.
"""
import os
import re
import shutil
import threading
import time

import pytest

from test_core_support import read_chain, reload_core, seal, vault  # noqa: F401  (sets sys.path)

import chain_client  # noqa: E402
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


def test_only_one_line_ending_is_removed():
    """Review finding: rstrip("\\r\\n") also ate extra CRs, so "amount=100\\r\\r\\r" verified."""
    prev = vault_hash.GENESIS_HASH
    assert vault_hash.canonical_line("amount=100\r\r\r\n") == "amount=100\r\r"
    assert vault_hash.window_hash(prev, ["amount=100\r\r\r\n"]) != vault_hash.window_hash(prev, ["amount=100\n"])


def test_invalid_utf8_byte_and_replacement_character_hash_differently():
    """Review finding: a lossy decode hashed byte FF and a real U+FFFD the same."""
    prev = vault_hash.GENESIS_HASH
    real_fffd = vault_hash.split_log_lines("user=\ufffd ok\n".encode("utf-8"))
    broken_byte = vault_hash.split_log_lines(b"user=\xff ok\n")
    assert vault_hash.window_hash(prev, real_fffd) != vault_hash.window_hash(prev, broken_byte)
    # Decoding keeps every byte, so encoding gives back the original file.
    raw = b"ok\n\xff\xfe bad\n\xc3\xa9 fine\n"
    assert vault_hash.encode_log_text("".join(vault_hash.split_log_lines(raw))) == raw


def test_valid_utf8_hash_is_unchanged_by_the_byte_exact_encoding():
    """For normal (valid UTF-8) logs, v2 is exactly sha256 of the canonical JSON."""
    import hashlib
    import json
    lines = ["caf\u00e9 user=\u00fc\n", "plain\n"]
    payload = json.dumps({"v": 2, "prev": "p", "lines": ["caf\u00e9 user=\u00fc", "plain"]},
                         ensure_ascii=False, separators=(",", ":"), sort_keys=True)
    assert vault_hash.window_hash("p", lines) == hashlib.sha256(payload.encode("utf-8")).hexdigest()


def test_split_log_lines_only_splits_on_newline():
    data = "one\u2028still one\nsecond\npartial".encode("utf-8")
    assert vault_hash.split_log_lines(data) == ["one\u2028still one\n", "second\n", "partial"]


# ---- sealing ----------------------------------------------------------------------

def test_seal_writes_v2_entry_with_iso_utc_timestamp(vault):
    entry = seal(vault, "line a", "line b")
    assert entry["hash_version"] == 2
    assert re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", entry["timestamp"])
    assert entry["window_start"] is None and entry["window_end"] == entry["timestamp"]
    assert entry["window_hash"] == vault_hash.window_hash(vault_hash.GENESIS_HASH, ["line a", "line b"])
    assert read_chain(vault) == [entry]
    second = seal(vault, "line c")
    assert second["window_id"] == 1 and second["previous_hash"] == entry["window_hash"]
    assert second["window_start"] == entry["window_end"]     # lines came after the previous seal


def test_tampering_invalid_bytes_on_disk_is_detected(vault):
    """End to end: U+FFFD sealed, then replaced on disk by byte FF; or extra CRs appended."""
    vault.config.ensure_data_dir()
    with open(vault.config.LOG_FILE, "wb") as f:
        f.write("user=\ufffd ok\n".encode("utf-8") + b"amount=100\n")
    vault.hash_windows.seal_once()
    assert vault.statuses() == [(0, "PENDING_ANCHOR")]
    with open(vault.config.LOG_FILE, "wb") as f:
        f.write(b"user=\xff ok\namount=100\n")
    assert vault.statuses() == [(0, "TAMPERED")]
    with open(vault.config.LOG_FILE, "wb") as f:
        f.write("user=\ufffd ok\n".encode("utf-8") + b"amount=100\r\r\r\n")
    assert vault.statuses() == [(0, "TAMPERED")]


def test_line_with_invalid_utf8_can_be_sealed_verified_and_tampered(vault):
    vault.config.ensure_data_dir()
    with open(vault.config.LOG_FILE, "wb") as f:
        f.write(b"bad \xff byte\nsecond\nthird\n")
    entry = vault.hash_windows.seal_once()
    assert entry["lines"][0] == "bad \ufffd byte"           # readable copy only
    assert vault.statuses() == [(0, "PENDING_ANCHOR")]
    vault.live_demo.tamper_window(0)                         # changes line 1 only
    with open(vault.config.LOG_FILE, "rb") as f:
        assert f.read().startswith(b"bad \xff byte\n")       # other bytes kept exactly
    assert vault.statuses() == [(0, "TAMPERED")]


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


def test_stale_state_position_does_not_skip_new_logs(vault):
    """hash_state.json points past the end of logs.txt (e.g. logs.txt was
    emptied): the new lines are still sealed. Its higher window id is kept,
    because the ids it remembers may already be anchored."""
    state_io.write_json(vault.config.STATE_FILE, {"last_position": 10000, "next_window_id": 7})
    entry = seal(vault, "first line after reset")
    assert entry["window_id"] == 7 and entry["lines"] == ["first line after reset"]
    assert state_io.read_json(vault.config.STATE_FILE)["next_window_id"] == 8


def test_deleting_the_newest_anchored_record_never_reuses_its_id(vault, capsys):
    """Regression (README demo step 4): the next seal took id 2 again from
    hash_chain.json, sealed window 2's lines a second time, showed it TAMPERED
    and blocked anchoring forever."""
    fake = vault.use_chain()
    for w in range(3):
        seal(vault, f"w{w} a", f"w{w} b")
    assert vault.hash_windows.anchor_new_windows() == "anchored windows [0, 1, 2] in batch 0"
    vault.live_demo.attack_delete_window(2)
    assert vault.statuses() == [(0, "INTACT"), (1, "INTACT"), (2, "MISSING")]

    entry = seal(vault, "w3 a")
    assert entry["window_id"] == 3 and entry["lines"] == ["w3 a"]
    assert entry["previous_hash"] == fake.anchors[2][0]          # links to the deleted window
    assert "window records were deleted" in capsys.readouterr().out
    assert vault.hash_windows.anchor_new_windows() == "anchored windows [3] in batch 1"
    assert vault.statuses() == [(0, "INTACT"), (1, "INTACT"), (2, "MISSING"), (3, "INTACT")]


def rewrite_logs(vault, change):
    with open(vault.config.LOG_FILE, "rb") as f:
        lines = f.read().split(b"\n")[:-1]
    change(lines)
    with open(vault.config.LOG_FILE, "wb") as f:
        f.write(b"".join(line + b"\n" for line in lines))


def test_new_lines_after_a_deleted_sealed_line_are_all_sealed(vault, capsys):
    """Regression: the sealer counted lines, so after a sealed line was deleted
    the first honest new line was in no window."""
    seal(vault, "w0 a", "w0 b", "w0 c")
    seal(vault, "w1 a", "w1 b")
    rewrite_logs(vault, lambda lines: lines.pop(1))
    entry = seal(vault, "u13", "u14", "u15")
    assert entry["lines"] == ["u13", "u14", "u15"]
    assert "lines were deleted or inserted before window 1" in capsys.readouterr().out


def test_an_inserted_line_is_not_sealed_twice(vault):
    seal(vault, "w0 a", "w0 b")
    seal(vault, "w1 a", "w1 b")
    rewrite_logs(vault, lambda lines: lines.insert(1, b"injected"))
    assert seal(vault, "new")["lines"] == ["new"]


def test_truncated_logs_are_announced(vault, capsys):
    """Nobody can tell which lines are new once the newest window's lines are
    gone; the sealer says so instead of staying silent."""
    seal(vault, "w0 a", "w0 b")
    seal(vault, "w1 a", "w1 b")
    rewrite_logs(vault, lambda lines: lines.pop())
    vault.hash_windows.seal_once()
    assert "the log lines of window 1 were changed or deleted" in capsys.readouterr().out


def test_edited_line_length_does_not_confuse_the_sealer(vault):
    """Byte offsets shift when a line is edited; sealing is based on line counts."""
    seal(vault, "short", "lines")
    vault.live_demo.tamper_window(0)                   # makes a line longer
    entry = seal(vault, "new line")
    assert entry["lines"] == ["new line"]


def test_archive_and_reset_moves_evidence_and_continues_ids(vault):
    """Ids are never reused after a reset (review finding: reused ids collided
    with the old run's on-chain anchors)."""
    seal(vault, "old 1", "old 2")
    last_old = seal(vault, "old 3")
    result = vault.live_demo.archive_and_reset()
    archived = result["archived_to"]
    assert os.path.dirname(archived) == vault.config.ARCHIVE_DIR
    with open(os.path.join(archived, "logs.txt"), encoding="utf-8") as f:
        assert f.read() == "old 1\nold 2\nold 3\n"      # nothing was deleted
    assert len(state_io.read_json(os.path.join(archived, "hash_chain.json"))) == 2
    assert read_chain(vault) == []
    assert state_io.read_json(vault.config.STATE_FILE) == {"last_position": 0, "next_window_id": 2}
    runs = state_io.read_json(vault.hash_windows.ARCHIVED_RUNS_FILE)
    assert [(r["first_window_id"], r["next_window_id"]) for r in runs] == [(0, 2)]
    assert os.path.normpath(os.path.join(vault.data_dir, runs[0]["archived_to"])) == os.path.normpath(archived)

    # The hash chain continues too (it used to restart from genesis, so the new
    # windows could never be anchored after the old ones).
    assert runs[0]["last_window_hash"] == last_old["window_hash"]
    entry = seal(vault, "new run")
    assert entry["window_id"] == 2 and entry["previous_hash"] == last_old["window_hash"]
    assert vault.statuses() == [(2, "PENDING_ANCHOR")]    # offline check accepts the link

    vault.live_demo.archive_and_reset()                   # a second reset continues again
    third = seal(vault, "third run")
    assert third["window_id"] == 3 and third["previous_hash"] == entry["window_hash"]
    assert vault.statuses() == [(3, "PENDING_ANCHOR")]


# ---- the hash chain across resets (regression: reset broke anchoring) ----------------

def test_a_vault_that_was_never_reset_starts_from_genesis(vault):
    assert vault.hash_windows.run_start_hash() == vault_hash.GENESIS_HASH
    assert seal(vault, "first")["previous_hash"] == vault_hash.GENESIS_HASH
    assert vault.statuses() == [(0, "PENDING_ANCHOR")]


def test_after_reset_a_first_window_from_genesis_is_reported_offline(vault):
    """The offline link check now expects the archived run's last hash, so a
    rewritten first record (re-linked to genesis) is still caught."""
    seal(vault, "old")
    vault.live_demo.archive_and_reset()
    seal(vault, "new")
    chain = read_chain(vault)
    chain[0]["previous_hash"] = vault_hash.GENESIS_HASH
    chain[0]["window_hash"] = vault_hash.window_hash(vault_hash.GENESIS_HASH, ["new"])
    state_io.write_json(vault.config.CHAIN_FILE, chain)
    windows = vault.verification_core.get_report()["windows"]
    assert [(w["window_id"], w["status"]) for w in windows] == [(1, "TAMPERED")]
    assert "does not link to the last window hash of the archived run" in windows[0]["reason"]


def test_reset_twice_without_new_windows_keeps_the_link(vault):
    last = seal(vault, "a")
    vault.live_demo.archive_and_reset()
    vault.live_demo.archive_and_reset()                   # nothing sealed in between
    runs = state_io.read_json(vault.hash_windows.ARCHIVED_RUNS_FILE)
    assert [r["last_window_hash"] for r in runs] == [last["window_hash"]] * 2
    assert seal(vault, "b")["previous_hash"] == last["window_hash"]


def test_runs_archived_before_the_link_was_recorded_still_verify(vault):
    """archived_runs.json written by the old code has no last_window_hash; the
    run after it started from genesis and must not be reported as broken."""
    seal(vault, "old")
    vault.live_demo.archive_and_reset()
    runs = state_io.read_json(vault.hash_windows.ARCHIVED_RUNS_FILE)
    del runs[0]["last_window_hash"]
    state_io.write_json(vault.hash_windows.ARCHIVED_RUNS_FILE, runs)
    assert seal(vault, "new")["previous_hash"] == vault_hash.GENESIS_HASH
    assert vault.statuses() == [(1, "PENDING_ANCHOR")]


def test_reset_after_anchoring_links_to_the_anchored_last_hash(vault):
    """Even when the newest record was deleted before the reset (demo attack 2),
    the new run links to what the contract holds, so it can still be anchored."""
    fake = vault.use_chain()
    for w in range(3):
        seal(vault, f"w{w}")
    anchored_last = read_chain(vault)[-1]["window_hash"]
    assert vault.hash_windows.anchor_new_windows() == "anchored windows [0, 1, 2] in batch 0"
    vault.live_demo.attack_delete_window(2)
    vault.live_demo.archive_and_reset()
    runs = state_io.read_json(vault.hash_windows.ARCHIVED_RUNS_FILE)
    assert runs[0]["last_window_hash"] == anchored_last

    seal(vault, "n3")
    seal(vault, "n4")
    assert vault.hash_windows.anchor_new_windows() == "anchored windows [3, 4] in batch 1"
    assert fake.batches[-1]["first_window_id"] == 3
    # Window 2's record was deleted before the reset: it stays MISSING.
    assert vault.statuses() == [(2, "MISSING"), (3, "INTACT"), (4, "INTACT")]


def test_reset_of_a_run_that_was_never_anchored(vault):
    """The archived windows were never anchored: anchoring the new run anchors
    them first, from the archive, so the on-chain sequence has no gap."""
    seal(vault, "old a")
    seal(vault, "old b")                                  # chain offline: not anchored
    vault.live_demo.archive_and_reset()
    seal(vault, "new a")
    seal(vault, "new b")
    assert vault.statuses() == [(2, "PENDING_ANCHOR"), (3, "PENDING_ANCHOR")]

    fake = vault.use_chain()
    assert vault.hash_windows.anchor_new_windows() == "anchored windows [0, 1, 2, 3] in batch 0"
    assert fake.next_window_id() == 4
    report = vault.verification_core.get_report()
    assert [(w["window_id"], w["status"]) for w in report["windows"]] == [(2, "INTACT"), (3, "INTACT")]
    assert report["chain"]["reason"] is None
    assert vault.hash_windows.anchor_new_windows() == "nothing new to anchor"


def test_reset_with_chain_new_windows_are_pending_then_intact(vault):
    """Review finding (must-fix): after reset_demo with a chain, honest new
    windows were TAMPERED, old ids MISSING, and nothing could be anchored."""
    fake = vault.use_chain()
    for w in range(3):
        seal(vault, f"w{w} a", f"w{w} b")
    fake.anchor_pending(read_chain(vault))
    assert vault.statuses() == [(0, "INTACT"), (1, "INTACT"), (2, "INTACT")]

    vault.live_demo.archive_and_reset()
    entry = seal(vault, "fresh line after reset")
    assert entry["window_id"] == 3
    assert vault.statuses() == [(3, "PENDING_ANCHOR")]     # archived windows verified, not MISSING
    assert fake.anchor_pending(read_chain(vault))["anchored"] == [3]
    report = vault.verification_core.get_report()
    assert [(w["window_id"], w["status"]) for w in report["windows"]] == [(3, "INTACT")]
    assert report["chain"]["reason"] is None


def test_reset_continues_after_anchors_even_if_local_records_were_lost(vault):
    fake = vault.use_chain()
    for w in range(3):
        seal(vault, f"w{w}")
    fake.anchor_pending(read_chain(vault))
    state_io.write_json(vault.config.CHAIN_FILE, [])        # local records gone before the reset
    vault.live_demo.archive_and_reset()
    assert seal(vault, "new")["window_id"] == 3


def test_tampering_with_an_archived_run_is_still_detected(vault):
    fake = vault.use_chain()
    for w in range(2):
        seal(vault, f"w{w} a", f"w{w} b")
    fake.anchor_pending(read_chain(vault))
    archived = vault.live_demo.archive_and_reset()["archived_to"]

    with open(os.path.join(archived, "logs.txt"), "r+b") as f:
        data = f.read().replace(b"w1 a", b"w1 X")
        f.seek(0)
        f.write(data)
    windows = vault.verification_core.get_report()["windows"]
    assert [(w["window_id"], w["status"]) for w in windows] == [(1, "TAMPERED")]
    assert windows[0]["reason"].startswith("Archived in archive/")

    os.remove(os.path.join(archived, "hash_chain.json"))
    assert vault.statuses() == [(0, "MISSING"), (1, "MISSING")]


def test_removing_archived_runs_file_does_not_hide_anchored_windows(vault):
    fake = vault.use_chain()
    seal(vault, "a")
    fake.anchor_pending(read_chain(vault))
    vault.live_demo.archive_and_reset()
    os.remove(vault.hash_windows.ARCHIVED_RUNS_FILE)
    assert vault.statuses() == [(0, "MISSING")]


def test_archive_moves_the_data_folder_but_keeps_what_must_survive(vault):
    vault.use_chain()                       # deployment.json below: a reset then needs the chain
    seal(vault, "x")
    keep = ("api_keys.json", "audit_log.jsonl", "pending_approvals.json", "fcm_tokens.json", "deployment.json")
    for name in keep + ("cloud_sync_state.json", "some_other_state.json"):
        with open(os.path.join(vault.data_dir, name), "w") as f:
            f.write("{}\n")
    archived = vault.live_demo.archive_and_reset()["archived_to"]
    for name in keep + ("archived_runs.json", "archive"):
        assert os.path.exists(os.path.join(vault.data_dir, name)), name
    for name in ("logs.txt", "hash_chain.json", "hash_state.json", "cloud_sync_state.json",
                 "some_other_state.json"):
        assert os.path.exists(os.path.join(archived, name)), name
    assert not os.path.exists(os.path.join(vault.data_dir, "some_other_state.json"))
    assert not any(n.endswith(".lock") for n in os.listdir(archived))


def test_reset_is_refused_while_a_configured_chain_is_unavailable(vault, monkeypatch):
    """Regression: offline, the reset guessed the run's last window hash from the
    local records. After the newest anchored record was deleted the guess was
    wrong, so the new run could never be anchored."""
    fake = vault.use_chain()
    for w in range(3):
        seal(vault, f"w{w}")
    fake.anchor_pending(read_chain(vault))
    vault.live_demo.attack_delete_window(2)
    with open(vault.config.DEPLOYMENT_FILE, "w") as f:
        f.write('{"address": "0x5fbdb2315678afecb367f032d93f642f64180aa3", "chain_id": 31337}')
    monkeypatch.setattr(chain_client, "get_client", lambda: (None, "Cannot reach the node"))
    with pytest.raises(chain_client.ChainError, match="Refusing to reset"):
        vault.live_demo.archive_and_reset()
    assert not os.path.exists(vault.config.ARCHIVE_DIR)     # nothing was moved
    assert [e["window_id"] for e in read_chain(vault)] == [0, 1]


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


def test_window_seconds_flag_removed_so_status_cannot_disagree(vault):
    """--window-seconds changed the sealer but not /api/status window_seconds."""
    with pytest.raises(SystemExit):
        vault.hash_windows.main(["--window-seconds", "5", "--once"])


def test_windows_end_on_wall_clock_boundaries(vault):
    f = vault.hash_windows.seconds_until_next_boundary
    assert f(3600 * 10 + 600, 3600) == 3000
    assert f(3600 * 10, 3600) == 3600
    assert f(95.5, 30) == 24.5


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


def test_status_never_sees_a_reset_half_done(vault):
    """get_report() reads the vault under the chain lock, so a concurrent
    archive_and_reset() cannot show the old chain with the new, empty logs."""
    errors = []
    stop = threading.Event()

    def resetter():
        try:
            for i in range(8):
                seal(vault, f"run {i} line a", f"run {i} line b")
                vault.live_demo.archive_and_reset()
        finally:
            stop.set()

    def reader():
        while not stop.is_set():
            report = vault.verification_core.get_report()
            bad = [w for w in report["windows"] if w["status"] not in ("PENDING_ANCHOR",)]
            if bad or "Local vault error" in (report["chain"]["reason"] or ""):
                errors.append((bad, report["chain"]["reason"]))

    threads = [threading.Thread(target=resetter), threading.Thread(target=reader)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert errors == []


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


def test_a_reset_never_hides_tampered_or_missing_archived_windows(vault):
    """Problems that existed at the reset stay in the report, and so does any
    later change to the archive. (Review finding: archived_runs.json used to
    list "known problems" that were silenced, and a forged entry with a
    non-existent archive folder silenced every MISSING window.)"""
    fake = vault.use_chain()
    for w in range(3):
        seal(vault, f"w{w} a", f"w{w} b")
    fake.anchor_pending(read_chain(vault))
    vault.live_demo.tamper_window(1)                       # a demo attack before the reset
    archived = vault.live_demo.archive_and_reset()["archived_to"]
    assert "known_problems" not in state_io.read_json(vault.hash_windows.ARCHIVED_RUNS_FILE)[0]
    assert vault.statuses() == [(1, "TAMPERED")]
    assert "Archived in archive/" in vault.verification_core.get_report()["windows"][0]["reason"]

    chain = state_io.read_json(os.path.join(archived, "hash_chain.json"))
    state_io.write_json(os.path.join(archived, "hash_chain.json"), chain[:1])   # erase 1 and 2
    assert vault.statuses() == [(1, "MISSING"), (2, "MISSING")]


def test_a_forged_archived_run_cannot_silence_missing_windows(vault):
    fake = vault.use_chain()
    for w in range(3):
        seal(vault, f"w{w}")
    fake.anchor_pending(read_chain(vault))
    state_io.write_json(vault.config.CHAIN_FILE, [])        # the attacker deletes the evidence
    with open(vault.config.LOG_FILE, "w"):
        pass
    state_io.write_json(vault.hash_windows.ARCHIVED_RUNS_FILE, [{
        "first_window_id": 0, "next_window_id": 3, "archived_to": "archive/does-not-exist",
        "known_problems": {"0": "MISSING", "1": "MISSING", "2": "MISSING"},
        "last_window_hash": fake.batches[-1]["last_window_hash"]}])
    assert vault.statuses() == [(0, "MISSING"), (1, "MISSING"), (2, "MISSING")]
    assert vault.verify.main() == 1


def test_corrupt_archived_runs_file_is_reported_not_raised(vault):
    seal(vault, "a")
    with open(vault.hash_windows.ARCHIVED_RUNS_FILE, "w") as f:
        f.write('[{"first_window_id": "zero"}]')
    report = vault.verification_core.get_report()
    assert "archived_runs.json is unreadable" in report["chain"]["reason"]
    assert vault.verify.main() == 1


def test_reset_does_not_reuse_the_id_of_a_deleted_newest_record(vault):
    """Offline, hash_state.json still remembers an id whose record was deleted;
    it may already be anchored, so it must not be handed out again."""
    for w in range(3):
        seal(vault, f"w{w}")
    vault.live_demo.attack_delete_window(2)
    vault.live_demo.archive_and_reset()
    assert seal(vault, "new")["window_id"] == 3


# ---- purge_archive and archived evidence --------------------------------------------

def _age(path, days=40):
    long_ago = time.time() - days * 86400
    os.utime(path, (long_ago, long_ago))


def test_purge_keeps_unanchored_archives_and_purged_anchors_stay_missing(vault):
    import dual_custody
    seal(vault, "run1 w0")                                  # offline: never anchored
    run1 = vault.live_demo.archive_and_reset()["archived_to"]
    fake = vault.use_chain()
    seal(vault, "run2 w1")
    assert vault.hash_windows.anchor_new_windows() == "anchored windows [0, 1] in batch 0"
    run2 = vault.live_demo.archive_and_reset()["archived_to"]
    seal(vault, "run3 w2")                                  # not anchored yet
    run3 = vault.live_demo.archive_and_reset()["archived_to"]
    for folder in (run1, run2, run3):
        _age(folder)

    result = dual_custody._purge_archive({"older_than_days": 30})
    assert result["purged"] == sorted(os.path.basename(f) for f in (run1, run2))
    assert result["kept_unanchored"] == [os.path.basename(run3)]
    report = vault.verification_core.get_report()
    assert [(w["window_id"], w["status"]) for w in report["windows"]] == [(0, "MISSING"), (1, "MISSING")]
    assert "archive folder is gone (purged or deleted)" in report["windows"][0]["reason"]

    seal(vault, "run4 w3")
    assert vault.hash_windows.anchor_new_windows() == "anchored windows [2, 3] in batch 1"
    assert sorted(fake.anchors) == [0, 1, 2, 3]


def test_anchoring_names_a_missing_archive_folder(vault):
    seal(vault, "run1 w0")                                  # offline: never anchored
    archived = vault.live_demo.archive_and_reset()["archived_to"]
    shutil.rmtree(archived)
    seal(vault, "run2 w1")
    vault.use_chain()
    message = vault.hash_windows.anchor_new_windows()
    assert "windows 0..0 were never anchored" in message and "missing or unreadable" in message

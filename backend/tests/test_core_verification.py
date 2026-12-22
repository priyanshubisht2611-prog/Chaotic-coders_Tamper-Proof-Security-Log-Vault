"""
verification_core.get_report(): every window status, with and without a chain.
Items: onchain-hash-never-compared, dashboard-verifies-local-not-chain,
json-state-race-conditions (corrupt file -> no crash), hash-encoding-ambiguity (legacy v1).
"""
import json
import sys

from test_core_support import FakeChain, read_chain, seal, vault, write_chain  # noqa: F401  (sets sys.path)

import vault_hash  # noqa: E402


def three_windows(v):
    for w in range(3):
        seal(v, *(f"[2026-12-22 09:0{w}:0{i}] AUTH_SUCCESS user=u{i} ip=10.0.0.{i}" for i in range(4)))


def edit_log_line(v, index, new_text):
    with open(v.config.LOG_FILE, encoding="utf-8") as f:
        lines = f.readlines()
    lines[index] = new_text + "\n"
    with open(v.config.LOG_FILE, "w", encoding="utf-8", newline="\n") as f:
        f.writelines(lines)


def rehash_local_chain(v):
    """What a careful attacker does after editing logs.txt: rebuild hash_chain.json."""
    with open(v.config.LOG_FILE, "rb") as f:
        lines = vault_hash.split_log_lines(f.read())
    chain, pos, prev = read_chain(v), 0, vault_hash.GENESIS_HASH
    for e in chain:
        window = lines[pos: pos + e["num_lines"]]
        pos += e["num_lines"]
        e["previous_hash"] = prev
        e["window_hash"] = prev = vault_hash.window_hash(prev, window)
    write_chain(v, chain)


# ---- report shape ------------------------------------------------------------------

def test_report_has_exact_api_shape(vault):
    three_windows(vault)
    vault.use_chain().anchor_pending(read_chain(vault))
    report = vault.verification_core.get_report()
    assert set(report) == {"generated_at", "window_seconds", "chain", "summary", "windows"}
    assert set(report["chain"]) == {"connected", "chain_id", "address", "reason"}
    assert set(report["summary"]) == {"total", "intact", "tampered", "missing", "pending_anchor"}
    assert set(report["windows"][0]) == {
        "window_id", "status", "reason", "timestamp", "num_lines", "hash_version",
        "sealed_hash", "recomputed_hash", "anchored_hash", "anchored", "batch_id"}
    assert report["generated_at"].endswith("Z")
    assert report["window_seconds"] == vault.config.WINDOW_SECONDS
    json.dumps(report)   # must be JSON-serialisable as-is


# ---- with a chain ------------------------------------------------------------------

def test_untouched_anchored_windows_are_intact(vault):
    three_windows(vault)
    fake = vault.use_chain()
    fake.anchor_pending(read_chain(vault))
    report = vault.verification_core.get_report()
    assert report["chain"] == {"connected": True, "chain_id": 31337, "address": FakeChain.address, "reason": None}
    assert [w["status"] for w in report["windows"]] == ["INTACT"] * 3
    w0 = report["windows"][0]
    assert w0["anchored"] is True and w0["batch_id"] == 0
    assert w0["anchored_hash"] == w0["sealed_hash"] == w0["recomputed_hash"]   # 0x prefix normalised
    assert report["summary"] == {"total": 3, "intact": 3, "tampered": 0, "missing": 0, "pending_anchor": 0}


def test_edited_log_line_is_tampered_against_anchor(vault):
    three_windows(vault)
    vault.use_chain().anchor_pending(read_chain(vault))
    edit_log_line(vault, 1, "[2026-12-22 09:00:01] AUTH_SUCCESS user=root ip=6.6.6.6")
    report = vault.verification_core.get_report()
    assert [w["status"] for w in report["windows"]] == ["TAMPERED", "INTACT", "INTACT"]
    assert "on-chain anchor" in report["windows"][0]["reason"]


def test_logs_and_local_chain_rewritten_together_is_tampered(vault):
    """The original bug: rewriting logs.txt AND hash_chain.json consistently went unnoticed."""
    three_windows(vault)
    vault.use_chain().anchor_pending(read_chain(vault))
    edit_log_line(vault, 1, "[2026-12-22 09:00:01] AUTH_SUCCESS user=root ip=6.6.6.6")
    rehash_local_chain(vault)
    windows = vault.verification_core.get_report()["windows"]
    assert windows[0]["status"] == "TAMPERED"
    assert windows[0]["recomputed_hash"] == windows[0]["sealed_hash"] != windows[0]["anchored_hash"]
    assert "rewritten" in windows[0]["reason"]


def test_rewritten_local_seal_alone_is_tampered(vault):
    three_windows(vault)
    vault.use_chain().anchor_pending(read_chain(vault))
    chain = read_chain(vault)
    chain[1]["window_hash"] = "f" * 64
    write_chain(vault, chain)
    windows = vault.verification_core.get_report()["windows"]
    assert windows[1]["status"] == "TAMPERED"
    assert "Local record rewritten" in windows[1]["reason"]


def test_deleted_local_record_is_missing(vault):
    three_windows(vault)
    vault.use_chain().anchor_pending(read_chain(vault))
    write_chain(vault, read_chain(vault)[:2])          # delete the newest window's record
    report = vault.verification_core.get_report()
    assert vault.statuses() == [(0, "INTACT"), (1, "INTACT"), (2, "MISSING")]
    missing = report["windows"][2]
    assert missing["sealed_hash"] is None and missing["recomputed_hash"] is None
    assert missing["anchored"] is True and missing["hash_version"] is None
    assert report["summary"]["missing"] == 1


def test_window_whose_log_lines_are_gone_is_missing(vault):
    three_windows(vault)
    vault.use_chain().anchor_pending(read_chain(vault))
    with open(vault.config.LOG_FILE, encoding="utf-8") as f:
        kept = f.readlines()[:8]                       # window 2's lines are removed
    with open(vault.config.LOG_FILE, "w", encoding="utf-8", newline="\n") as f:
        f.writelines(kept)
    windows = vault.verification_core.get_report()["windows"]
    assert windows[2]["status"] == "MISSING"
    assert "log lines are gone" in windows[2]["reason"]


def test_sealed_but_not_anchored_is_pending_then_tampered_if_edited(vault):
    three_windows(vault)
    vault.use_chain().anchor_pending(read_chain(vault)[:2])
    assert vault.statuses() == [(0, "INTACT"), (1, "INTACT"), (2, "PENDING_ANCHOR")]
    edit_log_line(vault, 9, "forged")
    report = vault.verification_core.get_report()
    assert report["windows"][2]["status"] == "TAMPERED"
    assert report["windows"][2]["anchored"] is False


def test_chain_error_falls_back_to_local_seals(vault):
    three_windows(vault)
    fake = vault.use_chain()
    fake.anchor_pending(read_chain(vault))
    fake.fail_checks = True
    report = vault.verification_core.get_report()
    assert report["chain"]["connected"] is False
    assert "RPC connection refused" in report["chain"]["reason"]
    assert [w["status"] for w in report["windows"]] == ["PENDING_ANCHOR"] * 3


# ---- without a chain ---------------------------------------------------------------

def test_offline_matching_windows_are_pending_not_intact(vault):
    three_windows(vault)
    report = vault.verification_core.get_report()
    assert report["chain"]["connected"] is False
    assert report["chain"]["reason"] == "chain offline in this test"
    assert [w["status"] for w in report["windows"]] == ["PENDING_ANCHOR"] * 3
    assert all(w["anchored"] is False and w["anchored_hash"] is None for w in report["windows"])


def test_offline_edit_is_tampered(vault):
    three_windows(vault)
    edit_log_line(vault, 5, "forged")
    assert vault.statuses() == [(0, "PENDING_ANCHOR"), (1, "TAMPERED"), (2, "PENDING_ANCHOR")]


def test_offline_removed_middle_record_breaks_the_link(vault):
    three_windows(vault)
    chain = read_chain(vault)
    write_chain(vault, [chain[0], chain[2]])
    assert dict(vault.statuses())[2] == "TAMPERED"


def test_empty_vault_report(vault):
    report = vault.verification_core.get_report()
    assert report["windows"] == []
    assert report["summary"]["total"] == 0


def test_corrupt_chain_file_gives_reason_not_exception(vault):
    three_windows(vault)
    with open(vault.config.CHAIN_FILE, "w") as f:
        f.write('[{"window_id": 0, ')                       # half-written JSON
    report = vault.verification_core.get_report()
    assert report["windows"] == []
    assert vault.verification_core.LOCAL_VAULT_ERROR in report["chain"]["reason"]
    assert "hash_chain.json" in report["chain"]["reason"]


def test_malformed_chain_entries_give_reason_not_exception(vault):
    three_windows(vault)
    write_chain(vault, [{"num_lines": 4}, "garbage"])
    report = vault.verification_core.get_report()
    assert report["windows"] == []
    assert "malformed" in report["chain"]["reason"]


def test_corrupt_chain_with_chain_online_reports_anchored_windows_missing(vault):
    three_windows(vault)
    vault.use_chain().anchor_pending(read_chain(vault))
    with open(vault.config.CHAIN_FILE, "w") as f:
        f.write("not json")
    report = vault.verification_core.get_report()
    assert [w["status"] for w in report["windows"]] == ["MISSING"] * 3
    assert vault.verification_core.LOCAL_VAULT_ERROR in report["chain"]["reason"]


# ---- legacy v1 chains and compatibility -----------------------------------------------

def test_legacy_v1_entries_still_verify(vault):
    lines = ["[2026-01-01 00:00:00] AUTH_SUCCESS user=a ip=1.1.1.1", "  indented line  "]
    vault.add_lines(*lines)
    prev = vault_hash.GENESIS_HASH
    write_chain(vault, [{"window_id": 0, "timestamp": "2026-01-01 00:00:00", "num_lines": 2,
                         "lines": [l.strip() for l in lines], "previous_hash": prev,
                         "window_hash": vault_hash.window_hash(prev, lines, version=1)}])
    window = vault.verification_core.get_report()["windows"][0]
    assert window["status"] == "PENDING_ANCHOR"
    assert window["hash_version"] == 1


def test_get_all_window_statuses_wrapper(vault):
    three_windows(vault)
    windows, reason = vault.verification_core.get_all_window_statuses()
    assert [w["status"] for w in windows] == ["PENDING_ANCHOR"] * 3
    assert reason == "chain offline in this test"


def test_get_report_does_not_import_ollama(vault):
    sys.modules.pop("ollama_explainer", None)
    vault.verification_core.get_report()
    assert "ollama_explainer" not in sys.modules


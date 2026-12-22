"""Hash-chained audit trail and its API."""
import json

import pytest

import audit_trail
import config
from conftest import auth


def _write_lines(lines):
    with open(config.AUDIT_FILE, "w", encoding="utf-8", newline="\n") as f:
        f.write("\n".join(lines) + "\n")


def _lines():
    return open(config.AUDIT_FILE, encoding="utf-8").read().splitlines()


def test_entries_are_chained():
    a = audit_trail.log_action("alice", "ONE", {"x": 1}, role="admin", source_ip="127.0.0.1")
    b = audit_trail.log_action("bob", "TWO", role="operator")
    assert a["seq"] == 1 and b["seq"] == 2
    assert a["prev_hash"] == audit_trail.GENESIS_HASH
    assert b["prev_hash"] == a["entry_hash"]
    assert a["entry_hash"] == audit_trail.compute_entry_hash(a)
    assert set(a) == {"seq", "timestamp", "actor", "role", "action", "details",
                      "source_ip", "prev_hash", "entry_hash"}
    assert audit_trail.verify_audit() == {"intact": True, "entries": 2, "first_bad_seq": None}


def test_editing_a_middle_entry_is_detected():
    for i in range(5):
        audit_trail.log_action("alice", f"ACTION_{i}", role="admin")
    lines = _lines()
    entry = json.loads(lines[2])
    entry["actor"] = "mallory"                       # forge who did it
    lines[2] = json.dumps(entry)
    _write_lines(lines)
    assert audit_trail.verify_audit() == {"intact": False, "entries": 5, "first_bad_seq": 3}


def test_recomputing_the_edited_hash_still_breaks_the_next_link():
    for i in range(3):
        audit_trail.log_action("alice", f"ACTION_{i}")
    lines = _lines()
    entry = json.loads(lines[1])
    entry["action"] = "NOTHING_HAPPENED"
    entry["entry_hash"] = audit_trail.compute_entry_hash(entry)
    lines[1] = json.dumps(entry)
    _write_lines(lines)
    assert audit_trail.verify_audit()["first_bad_seq"] == 3


def test_deleting_a_middle_entry_is_detected():
    for i in range(4):
        audit_trail.log_action("alice", f"ACTION_{i}")
    lines = _lines()
    del lines[1]
    _write_lines(lines)
    result = audit_trail.verify_audit()
    assert result["intact"] is False and result["first_bad_seq"] == 2


def test_garbage_line_is_detected():
    audit_trail.log_action("alice", "A")
    with open(config.AUDIT_FILE, "a", encoding="utf-8") as f:
        f.write("not json\n")
    assert audit_trail.verify_audit()["first_bad_seq"] == 2


def test_empty_trail_is_intact():
    assert audit_trail.verify_audit() == {"intact": True, "entries": 0, "first_bad_seq": None}


@pytest.mark.parametrize("raw,expected", [(None, 100), ("0", 1), ("-1", 1), ("3", 3),
                                          ("9999", 500), ("abc", 100)])
def test_limit_is_clamped(raw, expected):
    assert audit_trail.clamp_limit(raw) == expected


def test_huge_details_are_truncated():
    entry = audit_trail.log_action("alice", "BIG", {"blob": "x" * 50000})
    assert entry["details"]["truncated"] is True
    assert len(json.dumps(entry)) < 6000


def test_api_audit_newest_first_and_clamped(client, keys):
    for i in range(3):
        audit_trail.log_action("alice", f"ACTION_{i}")
    resp = client.get("/api/audit?limit=0", headers=auth(keys["viewer"]))
    entries = resp.get_json()["entries"]
    assert [e["action"] for e in entries] == ["ACTION_2"]
    all_entries = client.get("/api/audit", headers=auth(keys["viewer"])).get_json()["entries"]
    assert [e["seq"] for e in all_entries] == [3, 2, 1]


def test_api_audit_verify_reports_tampering(client, keys):
    for i in range(3):
        audit_trail.log_action("alice", f"ACTION_{i}")
    ok = client.get("/api/audit/verify", headers=auth(keys["viewer"])).get_json()
    assert ok == {"success": True, "intact": True, "entries": 3, "first_bad_seq": None}
    lines = _lines()
    lines[0] = lines[0].replace("ACTION_0", "ACTION_X")
    _write_lines(lines)
    bad = client.get("/api/audit/verify", headers=auth(keys["viewer"])).get_json()
    assert bad["intact"] is False and bad["first_bad_seq"] == 1


def test_append_after_a_corrupt_last_line_keeps_the_chain_going():
    """A corrupt tail must not restart the chain at seq 1 / genesis (a fork)."""
    for i in range(3):
        audit_trail.log_action("alice", f"A{i}")
    with open(config.AUDIT_FILE, "a", encoding="utf-8", newline="\n") as f:
        f.write("{not json\n")
    entry = audit_trail.log_action("alice", "AFTER")
    assert entry["seq"] == 5
    assert entry["prev_hash"] != audit_trail.GENESIS_HASH
    import hashlib
    assert entry["prev_hash"] == hashlib.sha256(b"{not json").hexdigest()
    seqs = [json.loads(l)["seq"] for l in _lines() if l.startswith('{"')]
    assert len(seqs) == len(set(seqs))              # no repeated seq numbers
    assert audit_trail.verify_audit() == {"intact": False, "entries": 5, "first_bad_seq": 4}


def test_append_after_an_edited_seq_uses_the_line_count():
    audit_trail.log_action("alice", "ONE")
    lines = _lines()
    entry = json.loads(lines[0])
    entry["seq"] = 99
    _write_lines([json.dumps(entry)])
    assert audit_trail.log_action("alice", "TWO")["seq"] == 2

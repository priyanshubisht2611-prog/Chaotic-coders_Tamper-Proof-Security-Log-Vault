"""Dual custody: identity from the key, a second admin, expiry, execution, audit."""
import json
import os
import time
from datetime import timedelta

import pytest

import api_auth
import audit_trail
import config
import dual_custody
import live_demo
from conftest import auth


@pytest.fixture
def reset_calls(monkeypatch):
    """Fake live_demo.archive_and_reset (implemented by the core workstream)."""
    calls = []

    def fake_archive_and_reset():
        calls.append(1)
        return {"archived_to": os.path.join(config.ARCHIVE_DIR, "20261222T100000Z")}
    monkeypatch.setattr(live_demo, "archive_and_reset", fake_archive_and_reset, raising=False)
    return calls


def _request(client, key, action="reset_demo", details=None):
    return client.post("/api/actions/request", headers=auth(key),
                       json={"action": action, "details": details or {}})


def _audit_actions():
    return [e["action"] for e in reversed(audit_trail.read_audit(500))]


def test_requester_comes_from_key_not_body(client, keys, reset_calls):
    resp = client.post("/api/actions/request", headers=auth(keys["operator"]),
                       json={"action": "reset_demo", "requester": "mallory", "requested_by": "mallory"})
    assert resp.status_code == 200
    approval = resp.get_json()["approval"]
    assert approval["requested_by"] == "otto"
    assert approval["status"] == "PENDING"
    assert set(approval) == {"approval_id", "action", "details", "requested_by", "requested_at",
                             "expires_at", "status", "decided_by", "decided_at"}


def test_unknown_action_is_400(client, keys):
    resp = _request(client, keys["operator"], action="DELETE_LOGS")
    assert resp.status_code == 400


def test_full_flow_executes_handler_and_audits(client, keys, reset_calls):
    approval = _request(client, keys["admin"]).get_json()["approval"]
    pending = client.get("/api/actions/pending", headers=auth(keys["viewer"])).get_json()["pending"]
    assert [p["approval_id"] for p in pending] == [approval["approval_id"]]

    resp = client.post("/api/actions/approve", headers=auth(keys["admin2"]),
                       json={"approval_id": approval["approval_id"], "approver": "alice"})
    body = resp.get_json()
    assert resp.status_code == 200, body
    assert body["approval"]["status"] == "APPROVED"
    assert body["approval"]["decided_by"] == "bob"
    assert body["result"]["archived_to"].endswith("20261222T100000Z")
    assert reset_calls == [1]

    assert client.get("/api/actions/pending", headers=auth(keys["viewer"])).get_json()["pending"] == []
    assert _audit_actions() == ["ACTION_REQUESTED", "ACTION_APPROVED", "ACTION_EXECUTED"]
    entries = audit_trail.read_audit(10)
    assert entries[0]["actor"] == "bob" and entries[0]["role"] == "admin"
    assert entries[-1]["actor"] == "alice"


def test_self_approval_is_blocked(client, keys, reset_calls):
    approval = _request(client, keys["admin"]).get_json()["approval"]
    resp = client.post("/api/actions/approve", headers=auth(keys["admin"]),
                       json={"approval_id": approval["approval_id"]})
    assert resp.status_code == 409
    assert reset_calls == []
    # still pending for a different admin
    assert len(dual_custody.list_pending()) == 1


def test_cannot_approve_twice(client, keys, reset_calls):
    approval = _request(client, keys["operator"]).get_json()["approval"]
    first = client.post("/api/actions/approve", headers=auth(keys["admin"]),
                        json={"approval_id": approval["approval_id"]})
    second = client.post("/api/actions/approve", headers=auth(keys["admin2"]),
                         json={"approval_id": approval["approval_id"]})
    assert first.status_code == 200
    assert second.status_code == 409
    assert reset_calls == [1]


def test_unknown_approval_is_404(client, keys):
    resp = client.post("/api/actions/approve", headers=auth(keys["admin"]), json={"approval_id": "nope"})
    assert resp.status_code == 404


def test_expired_approval_cannot_be_approved(client, keys, reset_calls, monkeypatch):
    monkeypatch.setattr(config, "APPROVAL_TTL_SECONDS", 60)
    approval = _request(client, keys["operator"]).get_json()["approval"]
    later = dual_custody._now() + timedelta(seconds=61)
    monkeypatch.setattr(dual_custody, "_now", lambda: later)

    assert client.get("/api/actions/pending", headers=auth(keys["viewer"])).get_json()["pending"] == []
    resp = client.post("/api/actions/approve", headers=auth(keys["admin"]),
                       json={"approval_id": approval["approval_id"]})
    assert resp.status_code == 409
    assert "expired" in resp.get_json()["error"]
    assert reset_calls == []
    assert "ACTION_EXPIRED" in _audit_actions()


def test_ttl_comes_from_config(client, keys, monkeypatch):
    monkeypatch.setattr(config, "APPROVAL_TTL_SECONDS", 120)
    approval = _request(client, keys["operator"]).get_json()["approval"]
    start = dual_custody._parse_iso(approval["requested_at"])
    end = dual_custody._parse_iso(approval["expires_at"])
    assert (end - start).total_seconds() == 120


def test_reject(client, keys, reset_calls):
    approval = _request(client, keys["operator"]).get_json()["approval"]
    resp = client.post("/api/actions/reject", headers=auth(keys["admin"]),
                       json={"approval_id": approval["approval_id"], "reason": "not now"})
    assert resp.status_code == 200
    assert resp.get_json()["approval"]["status"] == "REJECTED"
    again = client.post("/api/actions/approve", headers=auth(keys["admin2"]),
                        json={"approval_id": approval["approval_id"]})
    assert again.status_code == 409
    assert reset_calls == []
    assert _audit_actions()[-1] == "ACTION_REJECTED"


def test_handler_failure_is_reported_not_hidden(client, keys, monkeypatch):
    def broken():
        raise OSError("disk full")
    monkeypatch.setattr(live_demo, "archive_and_reset", broken, raising=False)
    approval = _request(client, keys["operator"]).get_json()["approval"]
    resp = client.post("/api/actions/approve", headers=auth(keys["admin"]),
                       json={"approval_id": approval["approval_id"]})
    assert resp.status_code == 500
    assert "disk full" in resp.get_json()["error"]
    assert _audit_actions()[-1] == "ACTION_FAILED"


def test_rotate_keys_returns_new_key_once_but_never_stores_it(client, keys):
    approval = _request(client, keys["admin"], "rotate_keys", {"name": "otto"}).get_json()["approval"]
    resp = client.post("/api/actions/approve", headers=auth(keys["admin2"]),
                       json={"approval_id": approval["approval_id"]})
    new_key = resp.get_json()["result"]["new_key"]
    assert api_auth.authenticate(new_key)["name"] == "otto"
    assert api_auth.authenticate(keys["operator"]) is None
    for path in (config.PENDING_FILE, config.AUDIT_FILE):
        assert new_key not in open(path, encoding="utf-8").read()


def test_rotate_keys_unknown_principal_fails_at_request(client, keys):
    resp = _request(client, keys["admin"], "rotate_keys", {"name": "ghost"})
    assert resp.status_code == 400


def test_purge_archive_only_removes_old_snapshots(client, keys):
    old = os.path.join(config.ARCHIVE_DIR, "old")
    new = os.path.join(config.ARCHIVE_DIR, "new")
    os.makedirs(old)
    os.makedirs(new)
    long_ago = time.time() - 40 * 86400
    os.utime(old, (long_ago, long_ago))
    approval = _request(client, keys["admin"], "purge_archive", {"older_than_days": 30}).get_json()["approval"]
    resp = client.post("/api/actions/approve", headers=auth(keys["admin2"]),
                       json={"approval_id": approval["approval_id"]})
    assert resp.get_json()["result"]["purged"] == ["old"]
    assert not os.path.exists(old) and os.path.exists(new)


def test_purge_archive_rejects_bad_days(client, keys):
    resp = _request(client, keys["admin"], "purge_archive", {"older_than_days": 0})
    assert resp.status_code == 400


def test_concurrent_requests_do_not_corrupt_the_file(keys):
    import threading
    principal = {"name": "otto", "role": "operator"}
    threads = [threading.Thread(target=dual_custody.request_action, args=(principal, "reset_demo"))
               for _ in range(20)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    records = json.loads(open(config.PENDING_FILE, encoding="utf-8").read())
    assert len(records) == 20
    assert audit_trail.verify_audit() == {"intact": True, "entries": 20, "first_bad_seq": None}

"""Authentication, roles, CORS and the route table of docs/API.md."""
import json
import os
import re

import pytest

import api_auth
import config
import manage_keys
from conftest import auth

# Route table from docs/API.md (simulate-attack is tested separately: it is
# gated by demo mode before auth).
ROUTE_ROLES = {
    ("GET", "/api/health"): None,
    ("GET", "/api/status"): None,
    ("GET", "/api/llm-status"): None,
    ("GET", "/api/session"): "viewer",
    ("GET", "/api/user-scores"): "viewer",
    ("GET", "/api/audit"): "viewer",
    ("GET", "/api/audit/verify"): "viewer",
    ("GET", "/api/actions/pending"): "viewer",
    ("GET", "/api/ai-investigate"): "viewer",
    ("GET", "/api/fcm-status"): "viewer",
    ("POST", "/api/actions/request"): "operator",
    ("POST", "/api/cloud-sync"): "operator",
    ("POST", "/api/register-fcm-token"): "operator",
    ("POST", "/api/send-alert"): "operator",
    ("POST", "/api/breach-alert"): "operator",
    ("POST", "/api/risk-alerts"): "operator",
    ("POST", "/api/actions/approve"): "admin",
    ("POST", "/api/actions/reject"): "admin",
}


def _view_for(app, method, path):
    adapter = app.url_map.bind("localhost")
    endpoint, _ = adapter.match(path, method=method)
    return app.view_functions[endpoint]


@pytest.mark.parametrize("method,path", sorted(ROUTE_ROLES))
def test_route_table_matches_contract(app_module, method, path):
    view = _view_for(app_module.app, method, path)
    assert getattr(view, "required_role", None) == ROUTE_ROLES[(method, path)]


@pytest.mark.parametrize("method,path", sorted(k for k, v in ROUTE_ROLES.items() if v))
def test_protected_routes_reject_missing_key(client, keys, method, path):
    resp = client.open(path, method=method, json={})
    assert resp.status_code == 401
    assert resp.get_json()["success"] is False
    assert "X-API-Key" in resp.get_json()["error"]


def test_invalid_key_is_401(client, keys):
    resp = client.get("/api/session", headers=auth("sv_not-a-real-key"))
    assert resp.status_code == 401


def test_role_too_low_is_403(client, keys):
    resp = client.post("/api/actions/request", headers=auth(keys["viewer"]),
                       json={"action": "reset_demo"})
    assert resp.status_code == 403
    assert "operator" in resp.get_json()["error"]
    resp = client.post("/api/actions/approve", headers=auth(keys["operator"]),
                       json={"approval_id": "x"})
    assert resp.status_code == 403


def test_higher_role_is_accepted(client, keys):
    resp = client.get("/api/session", headers=auth(keys["admin"]))
    assert resp.status_code == 200
    assert resp.get_json() == {"success": True, "principal": "alice", "role": "admin"}


def test_key_in_query_string_is_rejected_even_if_valid(client, keys):
    resp = client.get(f"/api/session?api_key={keys['admin']}")
    assert resp.status_code == 401
    assert "query string" in resp.get_json()["error"]
    # ... also when the header is present too (the key has leaked into the URL)
    resp = client.get(f"/api/session?api_key={keys['admin']}", headers=auth(keys["admin"]))
    assert resp.status_code == 401


def test_authorization_bearer_header_is_not_accepted(client, keys):
    resp = client.get("/api/session", headers={"Authorization": f"Bearer {keys['admin']}"})
    assert resp.status_code == 401


def test_cors_preflight_needs_no_key_and_allows_configured_origin(client, keys):
    resp = client.options("/api/actions/approve", headers={
        "Origin": "http://localhost:3000",
        "Access-Control-Request-Method": "POST",
        "Access-Control-Request-Headers": "X-API-Key, Content-Type"})
    assert resp.status_code in (200, 204)
    assert resp.headers["Access-Control-Allow-Origin"] == "http://localhost:3000"
    assert "X-API-Key" in resp.headers["Access-Control-Allow-Headers"]


def test_cors_unknown_origin_gets_no_allow_header(client, monkeypatch):
    monkeypatch.setattr(config, "CORS_ORIGINS", ["http://localhost:3000"])
    resp = client.get("/api/health", headers={"Origin": "http://evil.example"})
    assert "Access-Control-Allow-Origin" not in resp.headers


def test_keys_are_stored_only_as_sha256(keys):
    stored = json.loads(open(config.API_KEYS_FILE, encoding="utf-8").read())
    text = json.dumps(stored)
    for key in keys.values():
        assert key not in text
        assert api_auth.hash_key(key) in text
    assert {p["role"] for p in stored["principals"]} == {"viewer", "operator", "admin"}


def test_authenticate_uses_constant_time_compare(keys, monkeypatch):
    calls = []
    real = api_auth.hmac.compare_digest
    monkeypatch.setattr(api_auth.hmac, "compare_digest", lambda a, b: calls.append(1) or real(a, b))
    assert api_auth.authenticate(keys["operator"]) == {"name": "otto", "role": "operator"}
    assert len(calls) == 4          # compared against every principal, no early exit


def test_no_keys_file_means_everything_protected_is_401(client):
    resp = client.get("/api/session", headers=auth("sv_anything"))
    assert resp.status_code == 401


def test_public_routes(client, report):
    assert client.get("/api/health").get_json()["success"] is True
    body = client.get("/api/status").get_json()
    assert body == {"success": True, **report}
    llm = client.get("/api/llm-status").get_json()
    assert llm == {"success": True, "available": False, "model": None}


def test_unknown_api_path_is_json_404(client):
    resp = client.get("/api/does-not-exist")
    assert resp.status_code == 404
    assert resp.get_json()["success"] is False


def test_unexpected_errors_do_not_leak_tracebacks(client, monkeypatch):
    import verification_core

    def boom():
        raise RuntimeError("secret internal detail")
    monkeypatch.setattr(verification_core, "get_report", boom, raising=False)
    resp = client.get("/api/status")
    assert resp.status_code == 500
    assert "secret internal detail" not in resp.get_data(as_text=True)


# ---- manage_keys CLI ------------------------------------------------------------------

def test_manage_keys_add_list_remove(capsys):
    assert manage_keys.main(["add", "carol", "operator"]) == 0
    out = capsys.readouterr().out
    key = out.strip().splitlines()[-1]
    assert key.startswith("sv_") and len(key) > 40
    assert api_auth.authenticate(key) == {"name": "carol", "role": "operator"}

    assert manage_keys.main(["list"]) == 0
    listing = capsys.readouterr().out
    assert "carol" in listing and key not in listing

    assert manage_keys.main(["add", "carol", "admin"]) == 1          # duplicate name
    assert manage_keys.main(["remove", "carol"]) == 0
    assert api_auth.authenticate(key) is None
    assert manage_keys.main(["remove", "carol"]) == 1


def test_manage_keys_rejects_bad_role_and_name(capsys):
    with pytest.raises(SystemExit):
        manage_keys.main(["add", "dave", "root"])
    assert manage_keys.main(["add", "bad name!", "viewer"]) == 1


def test_rotate_key_invalidates_old_key(keys):
    new = api_auth.rotate_key("otto")
    assert api_auth.authenticate(keys["operator"]) is None
    assert api_auth.authenticate(new)["name"] == "otto"


# ---- frontend <-> backend contract ------------------------------------------------------

FRONTEND_SRC = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__)))), "frontend", "src")
API_PATH_RE = re.compile(r"""['"`](/api/[A-Za-z0-9/_-]+)""")


def _frontend_api_paths():
    paths = set()
    for root, _dirs, files in os.walk(FRONTEND_SRC):
        for name in files:
            if name.endswith((".ts", ".tsx", ".js", ".jsx")):
                with open(os.path.join(root, name), encoding="utf-8", errors="replace") as f:
                    paths.update(p.rstrip("/") for p in API_PATH_RE.findall(f.read()))
    return paths


@pytest.mark.skipif(not os.path.isdir(FRONTEND_SRC), reason="frontend/src not present")
def test_every_api_path_the_frontend_calls_exists():
    """Catches a frontend calling a route the backend renamed or never had."""
    import dashboard_app
    backend_paths = {rule.rule for rule in dashboard_app.app.url_map.iter_rules()}
    called = _frontend_api_paths()
    assert called, "no /api/ paths found in frontend/src (did the scan break?)"
    assert sorted(called - backend_paths) == []

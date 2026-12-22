"""
API key authentication and role checks for the Flask API.

Why it works this way
- Keys are never stored in source code or in the frontend bundle. They live in
  config.API_KEYS_FILE (git-ignored) as SHA-256 hashes, so a leaked key file
  does not reveal usable keys. Create keys with `python backend/manage_keys.py`.
- The presented key is compared with hmac.compare_digest, which takes the same
  time whether the first or the last character differs (no timing side channel).
- Only the X-API-Key header is accepted. A key in the query string ends up in
  server logs, proxies and browser history, so such requests are rejected.
- Roles are ordered viewer < operator < admin; a route declares the lowest role
  it needs with @require_role("operator").

Key file format (see docs/API.md):
    {"principals": [{"name": "alice", "role": "admin", "key_sha256": "<hex>"}]}
"""
import hashlib
import hmac
import os
import re
import secrets
from functools import wraps

from flask import g, jsonify, request

import config
import state_io

ROLES = ("viewer", "operator", "admin")          # lowest to highest
ROLE_RANK = {role: rank for rank, role in enumerate(ROLES)}
KEY_PREFIX = "sv_"                               # makes keys easy to spot in a secret scanner
NAME_RE = re.compile(r"^[A-Za-z0-9._-]{1,64}$")


# ---- key file helpers (also used by manage_keys.py and dual custody) -------------

def hash_key(key):
    """SHA-256 hex digest of an API key. Only this digest is ever stored."""
    return hashlib.sha256(key.encode("utf-8")).hexdigest()


def generate_key():
    """A new random API key (256 bits of randomness)."""
    return KEY_PREFIX + secrets.token_urlsafe(32)


def _keys_path():
    return config.API_KEYS_FILE


def load_principals():
    """All principals in the key file: [{"name", "role", "key_sha256"}]."""
    data = state_io.read_json(_keys_path(), default={"principals": []})
    principals = data.get("principals", []) if isinstance(data, dict) else []
    return [p for p in principals
            if isinstance(p, dict) and p.get("name") and p.get("role") in ROLE_RANK
            and isinstance(p.get("key_sha256"), str)]


def _save(principals):
    state_io.write_json(_keys_path(), {"principals": principals})
    if os.name != "nt":
        os.chmod(_keys_path(), 0o600)    # owner-only; Windows uses the folder ACL instead


def _validate_name(name):
    if not NAME_RE.match(name or ""):
        raise ValueError("Name must be 1-64 characters: letters, digits, '.', '_' or '-'")


def add_principal(name, role):
    """Create a principal and return its new key. The key is not stored and
    cannot be recovered later, so the caller must show it to the user once."""
    _validate_name(name)
    if role not in ROLE_RANK:
        raise ValueError(f"Role must be one of {', '.join(ROLES)}")
    key = generate_key()
    with state_io.locked(_keys_path()):
        principals = load_principals()
        if any(p["name"] == name for p in principals):
            raise ValueError(f"Principal '{name}' already exists")
        principals.append({"name": name, "role": role, "key_sha256": hash_key(key)})
        _save(principals)
    return key


def remove_principal(name):
    """Delete a principal. Returns True if it existed."""
    with state_io.locked(_keys_path()):
        principals = load_principals()
        kept = [p for p in principals if p["name"] != name]
        if len(kept) == len(principals):
            return False
        _save(kept)
    return True


def rotate_key(name):
    """Replace a principal's key with a new one and return the new key.
    The old key stops working immediately."""
    key = generate_key()
    with state_io.locked(_keys_path()):
        principals = load_principals()
        for p in principals:
            if p["name"] == name:
                p["key_sha256"] = hash_key(key)
                _save(principals)
                return key
    raise ValueError(f"Unknown principal '{name}'")


REVOKED = "REVOKED"     # stored instead of a hash: no key can ever match it


def revoke_key(name):
    """Make a principal's current key stop working WITHOUT issuing a new one.

    Used by the dual-custody "rotate_keys" action. A new key is never created
    over HTTP: whoever received it would hold a second identity (for example an
    approver could become another admin and then approve their own requests).
    The owner gets a new key on the server with
    `python backend/manage_keys.py rotate <name>`."""
    with state_io.locked(_keys_path()):
        principals = load_principals()
        for p in principals:
            if p["name"] == name:
                p["key_sha256"] = REVOKED
                _save(principals)
                return
    raise ValueError(f"Unknown principal '{name}'")


def authenticate(presented_key):
    """Return {"name", "role"} for a valid key, else None."""
    if not presented_key:
        return None
    presented_hash = hash_key(presented_key)
    match = None
    for p in load_principals():
        # Compare against every entry (no early exit) so timing does not reveal
        # which entry matched.
        if hmac.compare_digest(presented_hash, p["key_sha256"]):
            match = p
    if match is None:
        return None
    return {"name": match["name"], "role": match["role"]}


def has_role(principal, minimum_role):
    return ROLE_RANK.get(principal.get("role"), -1) >= ROLE_RANK[minimum_role]


# ---- Flask decorator ----------------------------------------------------------------

def _error(status, message):
    return jsonify({"success": False, "error": message}), status


def require_role(minimum_role):
    """Route decorator: the caller must send a valid X-API-Key whose role is at
    least `minimum_role`. The principal is available as flask.g.principal."""
    if minimum_role not in ROLE_RANK:
        raise ValueError(f"Unknown role {minimum_role!r}")

    def decorator(view):
        @wraps(view)
        def wrapper(*args, **kwargs):
            # CORS preflight requests never carry credentials.
            if request.method == "OPTIONS":
                return "", 204
            if "api_key" in request.args:
                return _error(401, "API keys in the query string are not accepted. "
                                   "Send the key in the X-API-Key header.")
            key = request.headers.get("X-API-Key", "").strip()
            if not key:
                return _error(401, "Missing API key. Send it in the X-API-Key header.")
            principal = authenticate(key)
            if principal is None:
                return _error(401, "Invalid or revoked API key.")
            if not has_role(principal, minimum_role):
                return _error(403, f"This action needs the '{minimum_role}' role; "
                                   f"your key has '{principal['role']}'.")
            g.principal = principal
            return view(*args, **kwargs)
        wrapper.required_role = minimum_role     # lets tests check the route table
        return wrapper
    return decorator

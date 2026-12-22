"""
Manage the API keys of the Sentinel Vault backend.

    python backend/manage_keys.py add <name> <role>    # role: viewer | operator | admin
    python backend/manage_keys.py list
    python backend/manage_keys.py rotate <name>         # new key, same name and role
    python backend/manage_keys.py remove <name>

`add` prints the new key exactly once. Only its SHA-256 hash is saved (in
SENTINEL_API_KEYS_FILE, default data/api_keys.json), so copy the key into the
frontend login box or your password manager straight away. If it is lost,
run `rotate <name>`. A key revoked through the dashboard's dual-custody
"rotate_keys" action is replaced the same way; new keys are only ever printed
here, on the server console, never sent over HTTP.

Dual custody needs two different admins, e.g.:
    python backend/manage_keys.py add alice admin
    python backend/manage_keys.py add bob admin
"""
import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import api_auth  # noqa: E402
import config    # noqa: E402


def _use_utf8_console():
    """Windows consoles default to cp1252; never crash on a character it lacks."""
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")


def cmd_add(args):
    key = api_auth.add_principal(args.name, args.role)
    print(f"Created principal '{args.name}' with role '{args.role}'.")
    print("API key (shown only once, store it now):")
    print(key)
    return 0


def cmd_list(_args):
    principals = api_auth.load_principals()
    if not principals:
        print(f"No API keys yet in {config.API_KEYS_FILE}.")
        print("Create one with: python backend/manage_keys.py add <name> <role>")
        return 0
    print(f"{'NAME':<24} {'ROLE':<9} KEY HASH (prefix)")
    for p in principals:
        shown = "(revoked)" if p["key_sha256"] == api_auth.REVOKED else p["key_sha256"][:12] + "..."
        print(f"{p['name']:<24} {p['role']:<9} {shown}")
    return 0


def cmd_rotate(args):
    key = api_auth.rotate_key(args.name)
    print(f"New key for '{args.name}'; the old key no longer works.")
    print("API key (shown only once, store it now):")
    print(key)
    return 0


def cmd_remove(args):
    if api_auth.remove_principal(args.name):
        print(f"Removed principal '{args.name}'. Its key no longer works.")
        return 0
    print(f"No principal named '{args.name}'.", file=sys.stderr)
    return 1


def main(argv=None):
    _use_utf8_console()
    parser = argparse.ArgumentParser(description="Manage Sentinel Vault API keys.")
    sub = parser.add_subparsers(dest="command", required=True)

    p_add = sub.add_parser("add", help="create a principal and print its new key once")
    p_add.add_argument("name")
    p_add.add_argument("role", choices=api_auth.ROLES)
    p_add.set_defaults(func=cmd_add)

    p_list = sub.add_parser("list", help="list principals (never shows keys)")
    p_list.set_defaults(func=cmd_list)

    p_rot = sub.add_parser("rotate", help="replace a principal's key and print the new key once")
    p_rot.add_argument("name")
    p_rot.set_defaults(func=cmd_rotate)

    p_rm = sub.add_parser("remove", help="delete a principal and revoke its key")
    p_rm.add_argument("name")
    p_rm.set_defaults(func=cmd_remove)

    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except ValueError as e:
        print(f"Error: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())

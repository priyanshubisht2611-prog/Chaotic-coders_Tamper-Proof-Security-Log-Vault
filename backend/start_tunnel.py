"""
Expose the local API on a public https://*.trycloudflare.com URL (for a remote
demo only).

WARNING: anyone who learns the URL can reach your API. This script therefore
refuses to start unless:
  - debug mode is off (SENTINEL_DEBUG is not 1; the Werkzeug debugger must
    never be public), and
  - at least one API key exists (python backend/manage_keys.py add ...),
and it asks you to confirm with --yes.

Prerequisite: cloudflared (https://developers.cloudflare.com/cloudflare-one/
connections/connect-networks/downloads/) on your PATH or next to this script.

    python backend/start_tunnel.py --yes
"""
import argparse
import os
import re
import shutil
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import api_auth  # noqa: E402
import config    # noqa: E402
import state_io  # noqa: E402

TUNNEL_URL_RE = re.compile(r"https://[a-zA-Z0-9.-]+\.trycloudflare\.com")
WARNING = """
!!! PUBLIC EXPOSURE WARNING !!!
This publishes http://127.0.0.1:{port} to the internet. Anyone with the URL can
call every public route and try API keys against the others.
Only run it for a short demo, use strong keys, and stop it (Ctrl+C) afterwards.
"""


def preflight_problems():
    """Reasons not to start the tunnel (empty list = OK)."""
    problems = []
    if config.FLASK_DEBUG:
        problems.append("SENTINEL_DEBUG=1: the Flask debugger must never be exposed. Unset it.")
    if not api_auth.load_principals():
        problems.append("No API keys exist. Create them first: python backend/manage_keys.py add <name> <role>")
    return problems


def find_cloudflared():
    local = os.path.join(os.path.dirname(os.path.abspath(__file__)), "cloudflared.exe")
    return shutil.which("cloudflared") or (local if os.path.exists(local) else None)


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description="Publish the local API through a Cloudflare quick tunnel.")
    parser.add_argument("--yes", action="store_true", help="confirm that you understand the API becomes public")
    args = parser.parse_args(argv)

    print(WARNING.format(port=config.API_PORT))
    if config.DEMO_MODE:
        print("Note: SENTINEL_DEMO_MODE=1, so operator keys can tamper with log lines.\n")
    problems = preflight_problems()
    if problems:
        print("Refusing to start the tunnel:")
        for p in problems:
            print("  - " + p)
        return 1
    if not args.yes:
        print("Re-run with --yes to confirm.")
        return 2
    exe = find_cloudflared()
    if exe is None:
        print("cloudflared was not found on PATH. Install it first (see the docstring).")
        return 1

    proc = subprocess.Popen(
        [exe, "tunnel", "--url", f"http://127.0.0.1:{config.API_PORT}"],
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, bufsize=1,
    )
    try:
        for line in iter(proc.stdout.readline, ""):
            print(line, end="", flush=True)
            match = TUNNEL_URL_RE.search(line)
            if match:
                url = match.group(0)
                print(f"\n  PUBLIC URL: {url}\n", flush=True)
                state_io.write_text(config.data_path("tunnel_url.txt"), url + "\n")
    except KeyboardInterrupt:
        proc.terminate()
    return proc.wait()


if __name__ == "__main__":
    sys.exit(main())

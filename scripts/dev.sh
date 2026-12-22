#!/usr/bin/env bash
# Start the whole Sentinel Vault demo stack locally; Ctrl+C stops all of it.
#
#   bash scripts/dev.sh            (run scripts/setup.sh once first)
#
# Starts, in this order:
#   1. a Hardhat node on http://127.0.0.1:8545 (reused if one is already running)
#   2. deploys LogVault if the backend has no working deployment
#   3. backend/log_generator.py   writes demo security events
#   4. backend/hash_windows.py    seals a window every SENTINEL_WINDOW_SECONDS and anchors it
#   5. backend/dashboard_app.py   the API on http://127.0.0.1:5000 (demo mode on)
#   6. the Vite dev server        the dashboard on http://127.0.0.1:3000 (bound to 127.0.0.1 only;
#                                 frontend/vite.config.ts alone would listen on all interfaces)
# The output of each service goes to data/logs/<service>.log.
#
# Demo settings (export them before running to override):
#   SENTINEL_WINDOW_SECONDS=30                         short windows so the demo moves quickly
#   SENTINEL_DATA_DIR=<repo>/data/dev                  vault state of this demo stack
#   SENTINEL_API_KEYS_FILE=<repo>/data/api_keys.json   the file manage_keys.py uses by default
# SENTINEL_DEMO_MODE is always 1 here (it enables /api/simulate-attack).
#
# A Hardhat node keeps its chain in memory. When this script starts a NEW node,
# the anchors of the previous run are gone, so the previous data/dev folder is
# moved to data/dev-previous/<timestamp>/ (never deleted) and the demo starts fresh.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
IS_WINDOWS=0
case "$(uname -s)" in
    MINGW* | MSYS* | CYGWIN*)
        IS_WINDOWS=1
        ROOT="$(cd "$ROOT" && pwd -W)"   # C:/... form, understood by Python and Node
        ;;
esac
cd "$ROOT"

if [ -x backend/.venv/Scripts/python.exe ]; then
    PY="$ROOT/backend/.venv/Scripts/python.exe"
elif [ -x backend/.venv/bin/python ]; then
    PY="$ROOT/backend/.venv/bin/python"
else
    echo "backend/.venv not found. Run: bash scripts/setup.sh" >&2
    exit 1
fi
for dir in blockchain/node_modules frontend/node_modules; do
    [ -d "$dir" ] || { echo "$dir not found. Run: bash scripts/setup.sh" >&2; exit 1; }
done

export SENTINEL_WINDOW_SECONDS="${SENTINEL_WINDOW_SECONDS:-30}"
export SENTINEL_DATA_DIR="${SENTINEL_DATA_DIR:-$ROOT/data/dev}"
export SENTINEL_API_KEYS_FILE="${SENTINEL_API_KEYS_FILE:-$ROOT/data/api_keys.json}"
export SENTINEL_DEMO_MODE=1
export PYTHONUNBUFFERED=1   # so data/logs/*.log fill up as things happen
RPC_URL="${SENTINEL_RPC_URL:-http://127.0.0.1:8545}"
API_URL="http://127.0.0.1:${SENTINEL_PORT:-5000}"
LOG_DIR="$ROOT/data/logs"
mkdir -p "$LOG_DIR"

# ---- helpers ---------------------------------------------------------------------------
PIDS=""
NAMES=""
LAST_PID=""

# start_service NAME DIR COMMAND...   run COMMAND in DIR in the background
start_service() {
    local name="$1" dir="$2"
    shift 2
    (cd "$dir" && exec "$@") </dev/null >"$LOG_DIR/$name.log" 2>&1 &
    LAST_PID=$!
    PIDS="$PIDS $LAST_PID"
    NAMES="$NAMES $name"
    echo "  started $name (log: data/logs/$name.log)"
}

# kill_tree PID   stop a process and everything it started (npm and npx start children)
kill_tree() {
    local pid="$1" child
    if [ "$IS_WINDOWS" = 1 ]; then
        if [ -r "/proc/$pid/winpid" ]; then
            taskkill //F //T //PID "$(cat "/proc/$pid/winpid")" >/dev/null 2>&1 || true
        fi
    else
        for child in $(pgrep -P "$pid" 2>/dev/null); do
            kill_tree "$child"
        done
    fi
    kill "$pid" 2>/dev/null || true
}

STOPPING=0
cleanup() {
    [ "$STOPPING" = 1 ] && return
    STOPPING=1
    if [ -n "$PIDS" ]; then
        echo
        echo "Stopping services ..."
        for pid in $PIDS; do
            kill_tree "$pid"
        done
        wait 2>/dev/null || true
        echo "All services stopped. Logs are in data/logs/."
    fi
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

# answers URL [rpc]   true if URL answers (with an eth_chainId call for rpc)
PROBE='
import sys, urllib.request
url, mode = sys.argv[1], sys.argv[2]
body = b"{\"jsonrpc\":\"2.0\",\"id\":1,\"method\":\"eth_chainId\",\"params\":[]}" if mode == "rpc" else None
urllib.request.urlopen(urllib.request.Request(url, data=body, headers={"Content-Type": "application/json"}), timeout=2)
'
answers() {
    "$PY" -c "$PROBE" "$1" "${2:-http}" >/dev/null 2>&1
}

# wait_for NAME URL [rpc]   wait until the service started last answers (90 s at most)
wait_for() {
    local name="$1" url="$2" mode="${3:-http}" deadline=$((SECONDS + 90))
    while [ "$SECONDS" -lt "$deadline" ]; do
        if answers "$url" "$mode"; then
            echo "  $name is up: $url"
            return 0
        fi
        if ! kill -0 "$LAST_PID" 2>/dev/null; then
            echo "ERROR: $name exited during start-up; see its log in data/logs/." >&2
            exit 1
        fi
        sleep 1
    done
    echo "ERROR: $name did not answer at $url within 90 s; see its log in data/logs/." >&2
    exit 1
}

echo "Sentinel Vault dev stack"
echo "  data folder: $SENTINEL_DATA_DIR"
echo "  API keys:    $SENTINEL_API_KEYS_FILE"
echo "  windows:     $SENTINEL_WINDOW_SECONDS s"

# ---- 1. Hardhat node ---------------------------------------------------------------------
echo
echo "[1/6] Hardhat node"
if answers "$RPC_URL" rpc; then
    echo "  a node is already running at $RPC_URL; reusing it (this script will not stop it)"
else
    if [ -n "$(ls -A "$SENTINEL_DATA_DIR" 2>/dev/null)" ]; then
        if [ "$SENTINEL_DATA_DIR" = "$ROOT/data/dev" ]; then
            old="$ROOT/data/dev-previous/$(date -u +%Y%m%dT%H%M%SZ)"
            mkdir -p "$ROOT/data/dev-previous"
            mv "$SENTINEL_DATA_DIR" "$old"
            echo "  new chain: the previous demo data was moved to ${old#"$ROOT"/}"
        else
            echo "  WARNING: new chain, but $SENTINEL_DATA_DIR already holds a vault;"
            echo "  its earlier anchors are not on this chain."
        fi
    fi
    start_service hardhat-node "$ROOT/blockchain" npx hardhat node
    wait_for "Hardhat node" "$RPC_URL" rpc
fi
mkdir -p "$SENTINEL_DATA_DIR"

# ---- 2. contract -------------------------------------------------------------------------
echo
echo "[2/6] LogVault contract"
if (cd backend && "$PY" -c 'import sys, chain_client; sys.exit(0 if chain_client.get_client()[0] else 1)') >/dev/null 2>&1; then
    echo "  the existing deployment works: $SENTINEL_DATA_DIR/deployment.json"
elif ! "$PY" blockchain/deploy.py 2>&1 | tee "$LOG_DIR/deploy.log"; then
    echo "ERROR: deploy failed; see data/logs/deploy.log" >&2
    exit 1
fi

# ---- 3-5. backend ------------------------------------------------------------------------
echo
echo "[3/6] log generator"
start_service log-generator "$ROOT" "$PY" backend/log_generator.py
echo "[4/6] sealer and anchorer (hash_windows.py, one window every $SENTINEL_WINDOW_SECONDS s)"
start_service hash-windows "$ROOT" "$PY" backend/hash_windows.py
echo "[5/6] API (demo mode)"
start_service api "$ROOT" "$PY" backend/dashboard_app.py
wait_for "API" "$API_URL/api/health"

# ---- 6. frontend -------------------------------------------------------------------------
echo
echo "[6/6] dashboard (Vite)"
# --host 127.0.0.1 overrides `host: true` in vite.config.ts, so the dashboard and the
# /api proxy are not reachable from other machines on the network.
start_service frontend "$ROOT/frontend" npm run dev -- --host 127.0.0.1
wait_for "Dashboard" "http://127.0.0.1:3000/"

cat <<EOF

Everything is running. Press Ctrl+C to stop all services.

  Dashboard  http://127.0.0.1:3000
  API        $API_URL/api/status
  Logs       data/logs/

The first window is sealed and anchored within $SENTINEL_WINDOW_SECONDS s; click "Verify Logs" to refresh.
EOF
if [ ! -s "$SENTINEL_API_KEYS_FILE" ]; then
    cat <<EOF

No API keys yet, so only the public views work. In another terminal, create two admins:
  "$PY" backend/manage_keys.py add alice admin
  "$PY" backend/manage_keys.py add bob admin
EOF
fi

# ---- run until Ctrl+C or until a service exits ---------------------------------------------
while sleep 2; do
    set -- $NAMES
    for pid in $PIDS; do
        if ! kill -0 "$pid" 2>/dev/null; then
            echo "ERROR: $1 stopped unexpectedly; see data/logs/$1.log" >&2
            exit 1
        fi
        shift
    done
done

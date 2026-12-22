#!/usr/bin/env bash
# One-time setup for Sentinel Vault, from a clean clone.
#
#   bash scripts/setup.sh
#
# Works in Git Bash on Windows and in bash on macOS/Linux. It:
#   1. creates backend/.venv and installs the backend, dev (pytest) and
#      blockchain Python requirements into it,
#   2. runs `npm ci` in blockchain/ and compiles the LogVault contract,
#   3. runs `npm ci` in frontend/.
# Run it again at any time; it reuses the existing venv.
#
# Needs: Python 3.10+ (set PYTHON=/path/to/python to choose one) and
# Node.js 24.12+ with npm (the frontend's firebase SDK requires it).
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

step() { printf '\n==> %s\n' "$*"; }
die() { printf 'ERROR: %s\n' "$*" >&2; exit 1; }

# ---- find a Python 3.10+ ------------------------------------------------------
# On Windows "python3" may be the Microsoft Store stub, so every candidate is
# actually run before it is used.
find_python() {
    local candidate
    for candidate in "${PYTHON:-}" python3 python "py -3"; do
        [ -n "$candidate" ] || continue
        if $candidate -c 'import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)' >/dev/null 2>&1; then
            echo "$candidate"
            return 0
        fi
    done
    return 1
}

step "Checking tools"
PY_SYS="$(find_python)" || die "Python 3.10 or newer not found (set PYTHON=/path/to/python)."
echo "Python: $($PY_SYS --version 2>&1) ($PY_SYS)"
command -v node >/dev/null 2>&1 || die "Node.js not found. Install Node 24.12 or newer."
command -v npm >/dev/null 2>&1 || die "npm not found. It comes with Node.js."
NODE_VERSION="$(node --version)"
echo "Node:   $NODE_VERSION, npm $(npm --version)"
if ! node -e 'const [a,b]=process.versions.node.split(".").map(Number); process.exit(a>24||(a===24&&b>=12)?0:1)'; then
    echo "WARNING: the frontend needs Node 24.12 or newer (you have $NODE_VERSION); npm ci may warn or fail."
fi

# ---- Python virtual environment ----------------------------------------------
step "Python virtual environment: backend/.venv"
if [ ! -d backend/.venv ]; then
    $PY_SYS -m venv backend/.venv
fi
if [ -x backend/.venv/Scripts/python.exe ]; then
    VENV_PY=backend/.venv/Scripts/python.exe    # Windows
else
    VENV_PY=backend/.venv/bin/python            # macOS / Linux
fi
"$VENV_PY" -m pip install --upgrade pip
"$VENV_PY" -m pip install \
    -r backend/requirements.txt \
    -r backend/requirements-dev.txt \
    -r blockchain/requirements.txt

# ---- blockchain ---------------------------------------------------------------
step "Blockchain: npm ci and compile LogVault"
(cd blockchain && npm ci && npx hardhat compile)

# ---- frontend -----------------------------------------------------------------
step "Frontend: npm ci"
(cd frontend && npm ci)

cat <<EOF

Setup finished.

Next steps:
  1. Create two admin API keys (each key is printed once; save them):
       $VENV_PY backend/manage_keys.py add alice admin
       $VENV_PY backend/manage_keys.py add bob admin
  2. Start everything (Hardhat node, contract, log generator, sealer, API, dashboard):
       bash scripts/dev.sh
  3. Run the tests:
       $VENV_PY -m pytest backend/tests -q
EOF

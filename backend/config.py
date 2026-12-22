"""
Central configuration for Sentinel Vault.

Every file path, network setting and tunable lives here so that each script
works no matter which directory it is started from. Values come from
environment variables (see backend/.env.example) with safe local defaults.

Import from any backend module:      import config
Import from blockchain/ scripts:     sys.path.insert(0, <repo>/backend); import config
"""
import os

# ---- locations -------------------------------------------------------------
BACKEND_DIR = os.path.dirname(os.path.abspath(__file__))
REPO_ROOT = os.path.dirname(BACKEND_DIR)
BLOCKCHAIN_DIR = os.path.join(REPO_ROOT, "blockchain")
FRONTEND_DIST = os.path.join(REPO_ROOT, "frontend", "dist")

# All runtime state lives in one git-ignored folder. Override with
# SENTINEL_DATA_DIR (tests point this at a temporary directory).
DATA_DIR = os.path.abspath(os.environ.get("SENTINEL_DATA_DIR", os.path.join(REPO_ROOT, "data")))


def data_path(name):
    """Absolute path of a runtime state file inside DATA_DIR."""
    return os.path.join(DATA_DIR, name)


def ensure_data_dir():
    os.makedirs(DATA_DIR, exist_ok=True)
    return DATA_DIR


# Runtime state files (resolved at import time from DATA_DIR).
LOG_FILE = data_path("logs.txt")
CHAIN_FILE = data_path("hash_chain.json")
STATE_FILE = data_path("hash_state.json")
PENDING_FILE = data_path("pending_approvals.json")
AUDIT_FILE = data_path("audit_log.jsonl")
FCM_TOKENS_FILE = data_path("fcm_tokens.json")
CLOUD_SYNC_STATE_FILE = data_path("cloud_sync_state.json")
DEPLOYMENT_FILE = data_path("deployment.json")      # {address, chain_id, deployed_at, deployer}
ARCHIVE_DIR = data_path("archive")                    # evidence is archived here, never deleted

# ---- hashing windows ----------------------------------------------------------
# Length of one log window in seconds. The documented production value is
# one hour; demos can set SENTINEL_WINDOW_SECONDS=30 to see windows seal quickly.
WINDOW_SECONDS = int(os.environ.get("SENTINEL_WINDOW_SECONDS", "3600"))

# ---- blockchain -----------------------------------------------------------------
RPC_URL = os.environ.get("SENTINEL_RPC_URL", "http://127.0.0.1:8545")
# Optional: private key used to sign anchoring transactions. When unset, the
# first unlocked account of a local development node (Hardhat) is used.
ANCHOR_PRIVATE_KEY = os.environ.get("SENTINEL_ANCHOR_PRIVATE_KEY") or None
EXPECTED_CHAIN_ID = int(os.environ["SENTINEL_CHAIN_ID"]) if os.environ.get("SENTINEL_CHAIN_ID") else None
# The LogVault address to verify against, pinned OUTSIDE the data folder.
# deployment.json is in the data folder, so whoever can edit that folder could
# delete it (the chain then looks "not deployed") or point it at a contract of
# their own. With this set, get_client() refuses any other address.
CONTRACT_ADDRESS = os.environ.get("SENTINEL_CONTRACT_ADDRESS") or None
CONTRACT_ARTIFACT = os.path.join(
    BLOCKCHAIN_DIR, "artifacts", "contracts", "LogVault.sol", "LogVault.json"
)

# ---- API server -------------------------------------------------------------------
API_HOST = os.environ.get("SENTINEL_HOST", "127.0.0.1")
API_PORT = int(os.environ.get("SENTINEL_PORT", "5000"))
FLASK_DEBUG = os.environ.get("SENTINEL_DEBUG", "0") == "1"
# API keys: JSON file of principals with SHA-256 key hashes (see backend/.env.example).
API_KEYS_FILE = os.environ.get("SENTINEL_API_KEYS_FILE", data_path("api_keys.json"))
# Comma-separated origins allowed by CORS (the Vite dev server by default).
CORS_ORIGINS = [o.strip() for o in os.environ.get(
    "SENTINEL_CORS_ORIGINS", "http://localhost:3000,http://127.0.0.1:3000").split(",") if o.strip()]
# Demo-only endpoints (simulate-attack) are disabled unless this is set.
DEMO_MODE = os.environ.get("SENTINEL_DEMO_MODE", "0") == "1"
# Dual-custody approvals expire after this many seconds.
APPROVAL_TTL_SECONDS = int(os.environ.get("SENTINEL_APPROVAL_TTL_SECONDS", "900"))

# ---- optional integrations ------------------------------------------------------------
OLLAMA_URL = os.environ.get("SENTINEL_OLLAMA_URL", "http://127.0.0.1:11434")
OLLAMA_MODEL = os.environ.get("SENTINEL_OLLAMA_MODEL", "llama3.2")
FIREBASE_CREDENTIALS = os.environ.get("SENTINEL_FIREBASE_CREDENTIALS") or None   # path to service-account JSON
S3_BUCKET = os.environ.get("SENTINEL_S3_BUCKET") or None

"""
Optional off-site backup of sealed windows to Amazon S3.

Honest by design:
- If SENTINEL_S3_BUCKET is unset, boto3 is not installed or no AWS credentials
  are found, sync_to_cloud() says configured=False and uploads nothing. It
  never pretends a backup happened.
- A window is recorded as synced only after S3 confirmed its put_object.
  Failed uploads are retried on the next run.
- Objects are named by window id AND hash, so a re-sealed (or tampered and
  re-sealed) window is uploaded as a new object and never overwrites the copy
  that was backed up first. A window whose hash changed after it was synced is
  reported in "hash_changed".
- Objects are stored with S3 server-side encryption (SSE-S3, AES-256).

Sync state ({"synced": {"<window_id>": "<window_hash>"}}) lives in
config.CLOUD_SYNC_STATE_FILE. Install boto3 from requirements-optional.txt.
"""
import json
import logging
import threading

import config
import state_io

log = logging.getLogger(__name__)

NOT_CONFIGURED = "Cloud sync is not configured (set SENTINEL_S3_BUCKET)"


def _boto3():
    try:
        import boto3
        return boto3
    except ImportError:
        return None


def configuration_problem():
    """None when S3 sync can run, else a human-readable reason."""
    if not config.S3_BUCKET:
        return NOT_CONFIGURED
    boto3 = _boto3()
    if boto3 is None:
        return "Cloud sync needs boto3: pip install -r backend/requirements-optional.txt"
    if boto3.session.Session().get_credentials() is None:
        return "Cloud sync has no AWS credentials (set AWS_ACCESS_KEY_ID / AWS_SECRET_ACCESS_KEY or a profile)"
    return None


def make_s3_client():
    """Separate function so tests can replace it with a fake client."""
    return _boto3().client("s3")


def object_key(entry):
    return f"windows/window_{entry['window_id']}_{entry['window_hash'][:16]}.json"


def _load_state():
    state = state_io.read_json(config.CLOUD_SYNC_STATE_FILE, default={}) or {}
    state.setdefault("synced", {})
    return state


def sync_to_cloud():
    """Upload every sealed window that is not in S3 yet.
    Returns {"configured", "synced", "skipped", "failed", "hash_changed", "errors", "message"};
    when not configured: {"configured": False, "error": "..."}."""
    problem = configuration_problem()
    if problem:
        return {"configured": False, "error": problem}

    chain = state_io.read_json(config.CHAIN_FILE, default=[]) or []
    if isinstance(chain, dict):                 # tolerate {"windows": [...]} layouts
        chain = chain.get("windows", [])
    already = _load_state()["synced"]
    client = make_s3_client()

    uploaded, failed, hash_changed, errors = {}, [], [], []
    skipped = 0
    for entry in chain:
        wid, whash = str(entry.get("window_id")), entry.get("window_hash")
        if whash is None:
            continue
        if already.get(wid) == whash:
            skipped += 1
            continue
        if wid in already:
            hash_changed.append(entry["window_id"])
        try:
            client.put_object(
                Bucket=config.S3_BUCKET,
                Key=object_key(entry),
                Body=json.dumps(entry, indent=2, ensure_ascii=False).encode("utf-8"),
                ContentType="application/json",
                ServerSideEncryption="AES256",
            )
            uploaded[wid] = whash
        except Exception as e:          # network, permissions, ... : retry next run
            failed.append(entry["window_id"])
            errors.append(f"window {wid}: {type(e).__name__}: {e}")

    if uploaded:
        with state_io.locked(config.CLOUD_SYNC_STATE_FILE):
            state = _load_state()
            state["synced"].update(uploaded)
            state_io.write_json(config.CLOUD_SYNC_STATE_FILE, state)

    message = (f"Uploaded {len(uploaded)} window(s) to s3://{config.S3_BUCKET}; "
               f"{skipped} already backed up; {len(failed)} failed.")
    if hash_changed:
        message += f" Windows {hash_changed} changed hash since their last backup - investigate."
    return {"configured": True, "synced": len(uploaded), "skipped": skipped,
            "failed": len(failed), "hash_changed": hash_changed,
            "errors": errors, "message": message}


def _worker(interval_seconds, stop_event):
    while not stop_event.wait(interval_seconds):
        try:
            result = sync_to_cloud()
            if result.get("synced") or result.get("failed"):
                log.info("Cloud sync: %s", result["message"])
        except Exception:
            log.exception("Cloud sync failed")


def start_background_sync(interval_seconds=60):
    """Start periodic sync in a daemon thread, only if S3 is configured.
    Returns the stop Event, or None when not started."""
    problem = configuration_problem()
    if problem:
        log.info("Background cloud sync not started: %s", problem)
        return None
    stop = threading.Event()
    threading.Thread(target=_worker, args=(interval_seconds, stop), daemon=True).start()
    return stop

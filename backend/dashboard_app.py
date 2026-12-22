"""
Sentinel Vault - Flask API server.

Serves the JSON API described in docs/API.md and, when it has been built, the
React app from frontend/dist. In development the Vite dev server (port 3000)
calls this API directly, so CORS is allowed for config.CORS_ORIGINS only.

Run:  python backend/dashboard_app.py
      (host/port/debug from SENTINEL_HOST / SENTINEL_PORT / SENTINEL_DEBUG;
       defaults 127.0.0.1:5000 with debug off)

Security model in one paragraph: every non-public route needs an X-API-Key
whose role is high enough (api_auth.require_role). The authenticated principal
is the only source of "who did this" for the audit trail and dual custody.
Push notifications can only be triggered by operators, and are deduplicated
and rate-limited with keys computed on the server.
"""
import logging
import os
import re
import sys
import threading
import time

from flask import Flask, g, jsonify, request, send_from_directory

import api_auth
import audit_trail
import behavior_scoring
import cloud_db_sync
import config
import dual_custody
import live_demo
import ollama_explainer
import state_io
import verification_core
from api_auth import require_role

__version__ = "2.0.0"

log = logging.getLogger("sentinel.api")

app = Flask(__name__, static_folder=None)


# ---- helpers -----------------------------------------------------------------------------

def ok(**body):
    return jsonify({"success": True, **body}), 200


def fail(status, message, **extra):
    return jsonify({"success": False, "error": message, **extra}), status


def json_body():
    """The request's JSON object, or {} (never None, never a list)."""
    data = request.get_json(silent=True)
    return data if isinstance(data, dict) else {}


def audit(action, details=None):
    """Write an audit entry attributed to the authenticated principal."""
    principal = getattr(g, "principal", None) or {"name": "anonymous", "role": None}
    audit_trail.log_action(principal["name"], action, details,
                           role=principal["role"], source_ip=request.remote_addr)


# ---- CORS and errors ---------------------------------------------------------------------

@app.after_request
def add_cors_headers(response):
    """Only the configured frontend origins may call the API from a browser."""
    origin = request.headers.get("Origin")
    if origin and origin in config.CORS_ORIGINS:
        response.headers["Access-Control-Allow-Origin"] = origin
        response.headers["Access-Control-Allow-Methods"] = "GET, POST, OPTIONS"
        response.headers["Access-Control-Allow-Headers"] = "Content-Type, X-API-Key"
        response.headers["Access-Control-Max-Age"] = "600"
    response.headers["Vary"] = "Origin"
    return response


@app.errorhandler(404)
def not_found(_e):
    return fail(404, "Not found")


@app.errorhandler(405)
def method_not_allowed(_e):
    return fail(405, "Method not allowed")


@app.errorhandler(Exception)
def unexpected_error(e):
    """Log the traceback on the server; never send it to the client."""
    from werkzeug.exceptions import HTTPException
    if isinstance(e, HTTPException):
        return fail(e.code or 500, e.description or "HTTP error")
    log.exception("Unhandled error on %s %s", request.method, request.path)
    return fail(500, "Internal server error")


# ---- public routes -------------------------------------------------------------------------

@app.route("/api/health")
def api_health():
    return ok(version=__version__)


@app.route("/api/status")
def api_status():
    return ok(**verification_core.get_report())


@app.route("/api/llm-status")
def api_llm_status():
    available = ollama_explainer.is_ollama_available()
    return ok(available=available, model=config.OLLAMA_MODEL if available else None)


# ---- viewer routes ---------------------------------------------------------------------------

@app.route("/api/session")
@require_role("viewer")
def api_session():
    return ok(principal=g.principal["name"], role=g.principal["role"])


@app.route("/api/user-scores")
@require_role("viewer")
def api_user_scores():
    return ok(**behavior_scoring.calculate_all_scores())


@app.route("/api/audit")
@require_role("viewer")
def api_audit():
    limit = audit_trail.clamp_limit(request.args.get("limit"))
    return ok(entries=audit_trail.read_audit(limit))


@app.route("/api/audit/verify")
@require_role("viewer")
def api_audit_verify():
    return ok(**audit_trail.verify_audit())


@app.route("/api/actions/pending")
@require_role("viewer")
def api_actions_pending():
    return ok(pending=dual_custody.list_pending())


# At most this many LLM calls are ATTEMPTED per request (successful or not);
# the remaining windows get the instant rule-based explanation. Together with
# "stop after the first failure" this bounds one request to roughly
# 1.5 s + 3 x 30 s even when Ollama is slow or broken.
MAX_LLM_EXPLANATIONS = 3


@app.route("/api/ai-investigate")
@require_role("viewer")
def api_ai_investigate():
    """Explain verification results. Works with the chain offline: the report
    then contains local-seal results, which are explained like any other."""
    report = verification_core.get_report()
    chain_connected = bool((report.get("chain") or {}).get("connected"))
    windows = report.get("windows") or []

    raw_id = request.args.get("window_id")
    if raw_id is not None:
        try:
            window_id = int(raw_id)
        except ValueError:
            return fail(400, "window_id must be an integer")
        window = next((w for w in windows if w.get("window_id") == window_id), None)
        if window is None:
            return fail(404, f"Window {window_id} not found")
        result = ollama_explainer.explain_window(window, chain_connected)
        return ok(window_id=window_id, status=window.get("status"), **result)

    to_explain = [w for w in windows if w.get("status") != "INTACT"]
    # Probe Ollama once per request, and only if some window would use it.
    llm_ok = (any(w.get("status") in ollama_explainer.LLM_STATUSES for w in to_explain)
              and ollama_explainer.is_ollama_available())
    attempts_left = MAX_LLM_EXPLANATIONS
    investigations = []
    for window in to_explain:
        try_llm = llm_ok and attempts_left > 0 and window.get("status") in ollama_explainer.LLM_STATUSES
        if try_llm:
            attempts_left -= 1               # counts failures too: each costs time
        result = ollama_explainer.explain_window(window, chain_connected,
                                                 use_llm=try_llm, check_available=False)
        if try_llm and result["source"] != "ollama":
            llm_ok = False                   # Ollama failed once: do not wait on it again
        investigations.append({"window_id": window.get("window_id"),
                               "status": window.get("status"), **result})
    return ok(investigations=investigations)


# ---- dual custody ------------------------------------------------------------------------------

def _custody_error(e):
    return fail(e.status_code, str(e))


@app.route("/api/actions/request", methods=["POST"])
@require_role("operator")
def api_actions_request():
    body = json_body()
    try:
        approval = dual_custody.request_action(g.principal, body.get("action"),
                                               body.get("details"), source_ip=request.remote_addr)
    except dual_custody.CustodyError as e:
        return _custody_error(e)
    return ok(approval=approval)


@app.route("/api/actions/approve", methods=["POST"])
@require_role("admin")
def api_actions_approve():
    try:
        approval, result = dual_custody.approve(json_body().get("approval_id"), g.principal,
                                                source_ip=request.remote_addr)
    except dual_custody.CustodyError as e:
        return _custody_error(e)
    if "error" in result:
        return fail(500, f"Approved, but the action failed: {result['error']}",
                    approval=approval, result=result)
    return ok(approval=approval, result=result)


@app.route("/api/actions/reject", methods=["POST"])
@require_role("admin")
def api_actions_reject():
    body = json_body()
    try:
        approval = dual_custody.reject(body.get("approval_id"), g.principal,
                                       reason=body.get("reason"), source_ip=request.remote_addr)
    except dual_custody.CustodyError as e:
        return _custody_error(e)
    return ok(approval=approval)


# ---- demo -----------------------------------------------------------------------------------------

@app.route("/api/simulate-attack", methods=["POST"])
def api_simulate_attack():
    # Checked before auth so that, outside demo mode, the route looks absent.
    if not config.DEMO_MODE:
        return fail(404, "Not found")
    return _simulate_attack()


@require_role("operator")
def _simulate_attack():
    window_id = json_body().get("window_id")
    if window_id is not None and (not isinstance(window_id, int) or isinstance(window_id, bool)):
        return fail(400, "window_id must be an integer")
    try:
        result = live_demo.tamper_window(window_id)
    except ValueError as e:
        return fail(409, str(e))
    audit("SIMULATED_TAMPER", result)
    alerts.notify_breach(result["window_id"], "TAMPERED", background=True)
    return ok(window_id=result["window_id"], line_index=result["line_index"])


# ---- cloud sync ----------------------------------------------------------------------------------

@app.route("/api/cloud-sync", methods=["POST"])
@require_role("operator")
def api_cloud_sync():
    result = cloud_db_sync.sync_to_cloud()
    if not result["configured"]:
        return fail(503, result["error"], configured=False)
    audit("CLOUD_SYNC", {k: result[k] for k in ("synced", "skipped", "failed", "hash_changed")})
    return ok(**result)


# ---- push notifications (Firebase Cloud Messaging) -----------------------------------------------

_messaging = None
_messaging_lock = threading.Lock()


def get_messaging():
    """firebase_admin.messaging, initialised once from SENTINEL_FIREBASE_CREDENTIALS,
    or None when push is not configured. Tests replace this function."""
    global _messaging
    with _messaging_lock:
        if _messaging is not None:
            return _messaging
        if not config.FIREBASE_CREDENTIALS or not os.path.exists(config.FIREBASE_CREDENTIALS):
            return None
        try:
            import firebase_admin
            from firebase_admin import credentials, messaging
        except ImportError:
            log.warning("firebase-admin is not installed; push notifications disabled")
            return None
        if not firebase_admin._apps:
            firebase_admin.initialize_app(credentials.Certificate(config.FIREBASE_CREDENTIALS))
        _messaging = messaging
        return _messaging


TOKEN_RE = re.compile(r"^[A-Za-z0-9_:\-.]{20,4096}$")
MAX_TOKENS = 500
STALE_TOKEN_ERRORS = ("registration-token-not-registered", "invalid-registration-token",
                      "UnregisteredError", "Requested entity was not found")


def load_tokens():
    tokens = state_io.read_json(config.FCM_TOKENS_FILE, default=[])
    return [t for t in tokens if isinstance(t, str)] if isinstance(tokens, list) else []


def add_token(token):
    """Store a device token (atomic write, under the file lock). Returns the count."""
    with state_io.locked(config.FCM_TOKENS_FILE):
        tokens = load_tokens()
        if token not in tokens:
            if len(tokens) >= MAX_TOKENS:
                raise ValueError(f"Token store is full ({MAX_TOKENS} devices)")
            tokens.append(token)
            state_io.write_json(config.FCM_TOKENS_FILE, tokens)
        return len(tokens)


def remove_tokens(stale):
    """Remove only the given tokens from the store; every other token is kept."""
    if not stale:
        return
    with state_io.locked(config.FCM_TOKENS_FILE):
        tokens = load_tokens()
        stale = set(stale)
        kept = [t for t in tokens if t not in stale]
        if len(kept) != len(tokens):
            state_io.write_json(config.FCM_TOKENS_FILE, kept)


def dispatch_push(tokens, title, body, data, tag="sentinel-alert"):
    """Send one notification to each token in `tokens` (an explicit list: the
    stored token list is never swapped or cleared). Tokens that FCM reports as
    unregistered are removed from the store afterwards.
    Returns {"sent", "errors", "pruned"}."""
    messaging = get_messaging()
    if messaging is None or not tokens:
        return {"sent": 0, "errors": [], "pruned": 0}
    sent, errors, stale = 0, [], []
    for token in tokens:
        try:
            messaging.send(messaging.Message(
                notification=messaging.Notification(title=title, body=body),
                data={str(k): str(v) for k, v in data.items()},
                webpush=messaging.WebpushConfig(
                    notification=messaging.WebpushNotification(
                        title=title, body=body, icon="/favicon.ico", tag=tag,
                        require_interaction=True, renotify=True),
                    fcm_options=messaging.WebpushFCMOptions(link="/"),
                ),
                token=token,
            ))
            sent += 1
        except Exception as e:
            text = f"{type(e).__name__}: {e}"
            errors.append(text)
            if any(marker in text for marker in STALE_TOKEN_ERRORS):
                stale.append(token)
    remove_tokens(stale)
    return {"sent": sent, "errors": errors, "pruned": len(stale)}


DUPLICATE = "duplicate"
RATE_LIMITED = "rate_limited"


class AlertGate:
    """Deduplicates alerts by a server-side key and caps how often one kind of
    alert can be pushed.

    - the same key is let through at most once per `cooldown` seconds,
    - at most `max_per_minute` notifications pass in any 60 seconds,
    - old keys are pruned, so the memory used stays bounded.
    Each kind of alert has its own gate (see Alerts), so a flood of one kind
    can never silence another."""

    def __init__(self, cooldown=60, max_per_minute=10, clock=time.monotonic):
        self.cooldown = cooldown
        self.max_per_minute = max_per_minute
        self.clock = clock
        self._last_sent = {}
        self._recent = []
        self._lock = threading.Lock()

    def admit(self, keys):
        """Ask to send ONE notification covering `keys` (a list of strings).

        Returns (fresh, reason):
        - fresh  = the keys not already sent within the cooldown,
        - reason = None          -> send it; the fresh keys are now marked as sent,
                   DUPLICATE     -> every key was sent recently (fresh is empty),
                   RATE_LIMITED  -> too many notifications this minute; the fresh
                                    keys are NOT marked, so a later call can send them."""
        with self._lock:
            now = self.clock()
            self._last_sent = {k: t for k, t in self._last_sent.items() if now - t < self.cooldown}
            self._recent = [t for t in self._recent if now - t < 60]
            fresh = [k for k in dict.fromkeys(keys) if k not in self._last_sent]
            if not fresh:
                return [], DUPLICATE
            if len(self._recent) >= self.max_per_minute:
                return fresh, RATE_LIMITED
            for k in fresh:
                self._last_sent[k] = now
            self._recent.append(now)
            return fresh, None

    def reset(self):
        with self._lock:
            self._last_sent.clear()
            self._recent.clear()


class Alerts:
    """Server-side alert sending shared by several routes.

    Breach, risk and manual alerts have separate gates: before, they shared one
    budget, so a burst of risk alerts (or an operator sending manual alerts)
    could suppress a real breach alert in the same minute."""

    def __init__(self):
        # Breach keys are per window and status, so they are naturally rare;
        # the higher cap only stops a pathological flood.
        self.breach_gate = AlertGate(cooldown=60, max_per_minute=30)
        self.risk_gate = AlertGate(cooldown=60, max_per_minute=10)
        self.manual_gate = AlertGate(cooldown=60, max_per_minute=10)

    def reset(self):
        for gate in (self.breach_gate, self.risk_gate, self.manual_gate):
            gate.reset()

    def notify_breach(self, window_id, status, background=False):
        """Returns {"sent", "pruned", "suppressed": None | DUPLICATE | RATE_LIMITED}."""
        _fresh, reason = self.breach_gate.admit([f"breach:{status}:{window_id}"])
        if reason:
            return {"sent": 0, "pruned": 0, "suppressed": reason}
        what = "deleted" if status == "MISSING" else "tampered with"
        kwargs = dict(tokens=load_tokens(), title="VAULT BREACH DETECTED",
                      body=f"Window {window_id} has been {what}. Immediate investigation required.",
                      data={"window_id": window_id, "status": status, "severity": "breach"},
                      tag="sentinel-breach")
        if background:
            threading.Thread(target=dispatch_push, kwargs=kwargs, daemon=True).start()
            return {"sent": None, "pruned": None, "suppressed": None}
        return {**dispatch_push(**kwargs), "suppressed": None}


alerts = Alerts()


@app.route("/api/fcm-status")
@require_role("viewer")
def api_fcm_status():
    return ok(fcm_available=get_messaging() is not None, registered_devices=len(load_tokens()))


@app.route("/api/register-fcm-token", methods=["POST"])
@require_role("operator")
def api_register_fcm_token():
    token = json_body().get("token")
    if not isinstance(token, str) or not TOKEN_RE.match(token.strip()):
        return fail(400, "token must be an FCM registration token")
    try:
        count = add_token(token.strip())
    except ValueError as e:
        return fail(409, str(e))
    audit("FCM_TOKEN_REGISTERED", {"token_prefix": token[:12]})
    return ok(registered_count=count, message="Device registered for push notifications.")


@app.route("/api/send-alert", methods=["POST"])
@require_role("operator")
def api_send_alert():
    """Operator-written notification to one registered device or to all of them."""
    body = json_body()
    title = str(body.get("title") or "Sentinel Vault alert")[:120]
    text = str(body.get("body") or "Anomaly detected in your security log vault.")[:500]
    severity = str(body.get("severity") or "info")[:20]
    target = body.get("token")

    if get_messaging() is None:
        return fail(503, "Push notifications are not configured on the server", fcm_available=False)
    stored = load_tokens()
    if target is not None and target not in stored:
        return fail(404, "That device token is not registered")
    tokens = [target] if target is not None else stored
    if not tokens:
        return fail(409, "No registered devices to notify")
    _fresh, reason = alerts.manual_gate.admit([f"manual:{g.principal['name']}:{title}:{target}"])
    if reason:
        return fail(429, f"Alert suppressed: {reason.replace('_', ' ')}",
                    deduped=reason == DUPLICATE, rate_limited=reason == RATE_LIMITED)

    result = dispatch_push(tokens, title, text, {"severity": severity, "source": "sentinel-vault"},
                           tag="sentinel-vault-alert")
    audit("PUSH_ALERT_SENT", {"title": title, "severity": severity,
                              "broadcast": target is None, "sent": result["sent"]})
    return ok(**result, message=f"Notification sent to {result['sent']}/{len(tokens)} device(s).")


@app.route("/api/breach-alert", methods=["POST"])
@require_role("operator")
def api_breach_alert():
    """Push a breach alert for a window that the SERVER confirms is TAMPERED or
    MISSING. The client only names the window; status and dedup key come from
    the verification report, so arbitrary ids cannot be used to spam devices."""
    window_id = json_body().get("window_id")
    if not isinstance(window_id, int) or isinstance(window_id, bool):
        return fail(400, "window_id must be an integer")
    window = next((w for w in verification_core.get_report().get("windows", [])
                   if w.get("window_id") == window_id), None)
    if window is None:
        return fail(404, f"Window {window_id} not found")
    if window.get("status") not in ("TAMPERED", "MISSING"):
        return fail(409, f"Window {window_id} is {window.get('status')}; no breach to report")
    result = alerts.notify_breach(window_id, window["status"])
    reason = result["suppressed"]
    if reason:
        message = ("Alert already sent for this window in the last minute" if reason == DUPLICATE
                   else "Alert suppressed: breach alert rate limit reached, try again in a minute")
        return ok(sent=0, deduped=reason == DUPLICATE, rate_limited=reason == RATE_LIMITED,
                  message=message)
    audit("BREACH_ALERT_SENT", {"window_id": window_id, "status": window["status"],
                                "sent": result["sent"]})
    return ok(sent=result["sent"], pruned=result["pruned"], deduped=False, rate_limited=False,
              fcm_available=get_messaging() is not None,
              message=f"Breach alert sent to {result['sent']} device(s).")


@app.route("/api/risk-alerts", methods=["POST"])
@require_role("operator")
def api_risk_alerts():
    """Push ONE notification summarising the HIGH-risk users and detected
    attacks (server-computed) that were not already alerted in the last minute.
    Batching means a long list of risky users costs one push, never a flood."""
    analysis = behavior_scoring.calculate_all_scores()
    high = [s for s in analysis["scores"] if s["level"] == "HIGH"]
    candidates = {f"risk:{s['user']}": f"High-risk user {s['user']} (score {s['score']})"
                  for s in high}
    for a in analysis["alerts"]:
        key = f"attack:{a['type']}:{a['source_ip']}:{a['user']}:{a['window_start']}"
        candidates[key] = f"{a['type'].replace('_', ' ').title()}: {a['detail']}"

    fresh, reason = alerts.risk_gate.admit(list(candidates)) if candidates else ([], None)
    sent = 0
    if fresh and reason is None:
        lines = [candidates[k] for k in fresh]
        title = f"{len(lines)} security risk{'s' if len(lines) > 1 else ''} detected"
        text = "; ".join(lines[:3]) + (f" (+{len(lines) - 3} more)" if len(lines) > 3 else "")
        sent = dispatch_push(load_tokens(), title, text, {"severity": "high-risk"},
                             tag="sentinel-risk")["sent"]
        audit("RISK_ALERTS_SENT", {"keys": fresh, "sent": sent})
    alerted = fresh if reason is None else []
    return ok(high_risk_users=len(high), detections=len(analysis["alerts"]),
              alerted=[{"key": k, "summary": candidates[k]} for k in alerted], sent=sent,
              duplicates=len(candidates) - len(fresh),
              rate_limited=len(fresh) if reason == RATE_LIMITED else 0,
              fcm_available=get_messaging() is not None)


# ---- React app ------------------------------------------------------------------------------------

@app.route("/", defaults={"path": ""})
@app.route("/<path:path>")
def serve_react(path):
    """Serve the built React app; unknown paths fall back to index.html so the
    client-side router can handle them. Unknown /api/ paths stay JSON 404s."""
    if path.startswith("api/"):
        return fail(404, "Not found")
    dist = config.FRONTEND_DIST
    if not os.path.isdir(dist):
        return ("<h2>React frontend not built yet.</h2>"
                "<p>Run <code>cd frontend &amp;&amp; npm install &amp;&amp; npm run build</code>, "
                "or use the Vite dev server (<code>npm run dev</code>, port 3000).</p>"
                "<p>API health: <a href='/api/health'>/api/health</a></p>", 200)
    if path and os.path.isfile(os.path.join(dist, path)):
        return send_from_directory(dist, path)
    return send_from_directory(dist, "index.html")


# ---- entry point -------------------------------------------------------------------------------------

def use_utf8_console():
    """Windows consoles and pipes default to cp1252; without this, printing a
    character outside it raises UnicodeEncodeError and kills the server."""
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")


def startup_warnings():
    """Configuration problems worth printing at startup (also used by tests)."""
    warnings = []
    if not api_auth.load_principals():
        warnings.append("No API keys exist yet, so every protected route answers 401. "
                        "Create one: python backend/manage_keys.py add <name> admin")
    if config.FLASK_DEBUG:
        warnings.append("SENTINEL_DEBUG=1: the Werkzeug debugger is enabled. Never expose this server.")
    if config.API_HOST not in ("127.0.0.1", "localhost", "::1"):
        warnings.append(f"Listening on {config.API_HOST}: the API is reachable from other machines.")
    if config.DEMO_MODE:
        warnings.append("SENTINEL_DEMO_MODE=1: /api/simulate-attack can modify log lines.")
    return warnings


def main():
    use_utf8_console()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    config.ensure_data_dir()
    print("=" * 60)
    print("  Sentinel Vault - backend API")
    print(f"  http://{config.API_HOST}:{config.API_PORT}   (data: {config.DATA_DIR})")
    print("  Frontend dev server: cd frontend && npm run dev  ->  http://localhost:3000")
    print("=" * 60)
    for warning in startup_warnings():
        log.warning(warning)
    cloud_db_sync.start_background_sync(interval_seconds=60)
    app.run(host=config.API_HOST, port=config.API_PORT, debug=config.FLASK_DEBUG, use_reloader=False)


if __name__ == "__main__":
    main()

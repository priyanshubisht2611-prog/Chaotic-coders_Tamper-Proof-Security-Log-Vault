"""
Plain-language explanations of verification results, optionally written by a
local Ollama model.

This module NEVER decides whether a window is tampered: verification_core
decides that deterministically by comparing hashes. Here we only turn an
already-decided result into a short explanation for the dashboard.

- Model and URL come from config (SENTINEL_OLLAMA_URL / SENTINEL_OLLAMA_MODEL).
- Ollama runs locally; nothing is sent to an external service.
- If Ollama is not running, is slow (REQUEST_TIMEOUT_SECONDS) or fails, a
  rule-based explanation is returned instead, so the API always answers.
  The "source" field tells the UI which one it got.
"""
import logging

import requests

import config

log = logging.getLogger(__name__)

AVAILABILITY_TIMEOUT_SECONDS = 1.5
REQUEST_TIMEOUT_SECONDS = 30
# Only real problems are worth a (slow) LLM explanation.
LLM_STATUSES = ("TAMPERED", "MISSING")


def is_ollama_available():
    try:
        resp = requests.get(f"{config.OLLAMA_URL}/api/tags", timeout=AVAILABILITY_TIMEOUT_SECONDS)
        return resp.status_code == 200
    except requests.RequestException:
        return False


def rule_based_explanation(window, chain_connected=True):
    """Template explanation built only from the verification result."""
    wid = window.get("window_id")
    status = window.get("status")
    reason = window.get("reason")
    anchored = bool(window.get("anchored"))
    reference = "the hash anchored on the blockchain" if anchored else "the window's local seal"

    if status == "TAMPERED":
        text = (f"Window {wid} failed verification: the hash recomputed from the current "
                f"log lines does not match {reference}. At least one log line in this window "
                f"was changed, added or removed after it was sealed.")
    elif status == "MISSING":
        text = (f"Window {wid} is anchored on the blockchain, but its local record or its log "
                f"lines are gone. This points to deleted evidence rather than an edited line.")
    elif status == "PENDING_ANCHOR":
        text = (f"Window {wid} matches its local seal but is not anchored on the blockchain yet"
                + (" because the chain is offline." if not chain_connected else ".")
                + " It is only protected against tampering once it is anchored.")
    elif status == "INTACT":
        text = f"Window {wid} is intact: its recomputed hash matches {reference}."
    else:
        text = f"Window {wid} has status {status}."
    if reason and status in ("TAMPERED", "MISSING"):
        text += f" Verifier detail: {reason}."
    if not chain_connected and status != "PENDING_ANCHOR":
        text += " (The blockchain is offline, so only local seals were checked.)"
    return text


def _prompt(window, chain_connected):
    return (
        "You are a security analyst assistant. Write ONE short paragraph (2-3 sentences, "
        "plain language, no markdown) explaining this log integrity result to someone "
        "reading a dashboard. Be factual and do not speculate beyond what is given.\n\n"
        f"Window ID: {window.get('window_id')}\n"
        f"Status: {window.get('status')}\n"
        f"Verifier reason: {window.get('reason') or 'none'}\n"
        f"Line count: {window.get('num_lines', 'unknown')}\n"
        f"Anchored on blockchain: {bool(window.get('anchored'))}\n"
        f"Blockchain reachable: {chain_connected}\n"
        f"Sealed hash: {window.get('sealed_hash') or 'not available'}\n"
        f"Anchored hash: {window.get('anchored_hash') or 'not available'}\n"
        f"Recomputed hash: {window.get('recomputed_hash') or 'not available'}\n"
    )


def ask_ollama(prompt):
    """Return the model's answer, or None if Ollama is unavailable or fails."""
    try:
        resp = requests.post(
            f"{config.OLLAMA_URL}/api/generate",
            json={"model": config.OLLAMA_MODEL, "prompt": prompt, "stream": False,
                  "options": {"num_predict": 300}},
            timeout=REQUEST_TIMEOUT_SECONDS,
        )
        resp.raise_for_status()
        text = (resp.json().get("response") or "").strip()
    except (requests.RequestException, ValueError) as e:
        log.warning("Ollama request failed, using rule-based explanation: %s", e)
        return None
    if "</think>" in text:                     # reasoning models emit a think block first
        text = text.split("</think>")[-1].strip()
    return text or None


def explain_window(window, chain_connected=True, use_llm=True, check_available=True):
    """Explain one window of the /api/status report.
    check_available=False skips the availability probe (the caller already did it).
    Returns {"explanation", "source": "ollama" | "rule_based", "model": str | None}."""
    if (use_llm and window.get("status") in LLM_STATUSES
            and (not check_available or is_ollama_available())):
        text = ask_ollama(_prompt(window, chain_connected))
        if text:
            return {"explanation": text, "source": "ollama", "model": config.OLLAMA_MODEL}
    return {"explanation": rule_based_explanation(window, chain_connected),
            "source": "rule_based", "model": None}

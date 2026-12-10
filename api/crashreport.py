"""Crash reporting to our self-hosted GlitchTip (Sentry-compatible), errors only.

Unhandled exceptions otherwise die in the container log. Modelled on relay's
crashreport.py. Tracking issue: thejdubb02/agent-infra#615.

Rules:
  * No GLITCHTIP_DSN -> no-op. Nothing imported, nothing sent.
  * sentry_sdk missing -> no-op with a reason.
  * Nothing here may raise.
  * Health data must never reach a report. The server only holds ciphertext, but
    request bodies, share tokens (a share link opens a user's data) and Smart
    Import log lines (plaintext the user pasted) could still carry it, so bodies,
    cookies, query strings, auth headers and breadcrumbs are stripped, and an
    event that cannot be scrubbed is dropped.
  * The DSN embeds a key: never logged, only its presence is.
"""
import json
import os
import re

# Path segments that are credentials: /api/share/<token> opens a share link,
# /api/sync/<lookup_id> names a user's blob.
_TOKEN_PATH = re.compile(r"(/api/(?:share|sync)/)[^/?#\s\"'\\]+")
_SECRET_HEADERS = {"authorization", "cookie", "x-admin-token", "stripe-signature",
                   "x-forwarded-for", "x-real-ip"}

_state = {"enabled": False, "reason": "not initialised"}


def _import_sdk():
    try:
        import sentry_sdk
        return sentry_sdk, None
    except Exception as e:
        return None, f"sentry_sdk not installed ({e.__class__.__name__})"


def _scrub(event, _hint=None):
    """before_send. Never raises; an event that fails to scrub is dropped."""
    try:
        req = event.get("request") or {}
        for key in ("cookies", "query_string", "data"):
            req.pop(key, None)
        headers = req.get("headers")
        if isinstance(headers, dict):
            for k in list(headers):
                if k.lower() in _SECRET_HEADERS:
                    headers[k] = "[Filtered]"
        # Log lines (Smart Import logs LLM output) arrive as breadcrumb messages, not
        # only as data, so breadcrumbs go entirely.
        event.pop("breadcrumbs", None)
        return json.loads(_TOKEN_PATH.sub(r"\1<token>", json.dumps(event, default=str)))
    except Exception:
        return None


def init(dsn=None, sdk=None):
    """Returns {"enabled": bool, "reason": str}. Never raises. `sdk` is injectable for tests."""
    try:
        dsn = (dsn if dsn is not None else os.environ.get("GLITCHTIP_DSN", "")).strip()
        if not dsn:
            return _set(False, "no GLITCHTIP_DSN configured")
        if sdk is None:
            sdk, err = _import_sdk()
            if sdk is None:
                return _set(False, err)
        sdk.init(
            dsn=dsn,
            environment=os.environ.get("MGS_ENV", "prod"),
            traces_sample_rate=0.0,
            # Otherwise sentry-trace and baggage headers (baggage carries the DSN public
            # key) go to Stripe, OpenRouter, Resend and Herald on every call.
            trace_propagation_targets=[],
            send_default_pii=False,
            include_local_variables=False,
            max_request_body_size="never",
            before_send=_scrub,
        )
    except Exception as e:
        return _set(False, f"sdk.init failed ({e.__class__.__name__})")
    return _set(True, "ok")


def _set(enabled, reason):
    _state.update(enabled=enabled, reason=reason)
    return {"enabled": enabled, "reason": reason}


def status():
    """Log-safe one-liner. Never contains the DSN."""
    return "crash reporting: on" if _state["enabled"] else f"crash reporting: off ({_state['reason']})"

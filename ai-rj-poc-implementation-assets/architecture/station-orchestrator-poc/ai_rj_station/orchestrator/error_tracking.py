"""Optional Sentry error tracking (ENG-063). Does nothing unless SENTRY_DSN (or SENTRY_DSN_FILE) is set;
sentry_sdk is imported lazily, so it is only needed where error tracking is switched on.

    from error_tracking import init_sentry
    init_sentry("orchestrator")          # API: init_sentry("api") (FastAPI integration is automatic)

Environment: SENTRY_DSN, SENTRY_ENVIRONMENT (default "production"), SENTRY_RELEASE,
SENTRY_TRACES_SAMPLE_RATE (default 0 = errors only). Listener PII is never attached
(send_default_pii=False; request bodies are not sent)."""
from __future__ import annotations

import logging
import os

from paths import secret

log = logging.getLogger("error_tracking")

_enabled: str | None = None


def init_sentry(service: str, *, dsn: str | None = None, env=None) -> bool:
    """Initialise sentry_sdk once per process. Returns True when error tracking is on."""
    global _enabled
    env = os.environ if env is None else env
    dsn = (dsn if dsn is not None else secret("SENTRY_DSN")).strip()
    if not dsn:
        return False
    if _enabled:
        return True
    try:
        import sentry_sdk
    except ImportError:
        log.warning("SENTRY_DSN is set but sentry-sdk is not installed (pip install sentry-sdk); errors stay in logs")
        return False
    try:
        rate = float(env.get("SENTRY_TRACES_SAMPLE_RATE") or 0)
    except ValueError:
        rate = 0.0
    try:
        sentry_sdk.init(dsn=dsn, environment=env.get("SENTRY_ENVIRONMENT") or "production",
                        release=env.get("SENTRY_RELEASE") or None, traces_sample_rate=rate,
                        send_default_pii=False, max_request_body_size="never")
        sentry_sdk.set_tag("service", service)
    except Exception as e:                 # a bad DSN must never stop the station
        log.warning("sentry init failed: %s", e)
        return False
    _enabled = service
    log.info("sentry error tracking on (service=%s)", service)
    return True


def capture_exception(exc: BaseException | None = None) -> None:
    """Report an exception if Sentry is on (no-op otherwise)."""
    if not _enabled:
        return
    try:
        import sentry_sdk
        sentry_sdk.capture_exception(exc)
    except Exception:
        pass

"""Read errors from inside the app instead of from the hosting dashboard.

Render's log screen kept returning an empty viewer, so a failing request could
not be diagnosed from outside. Every handled exception now leaves a row in
debug_errors: when, where, the exception type and text, and the top of the
stack. Writing is best-effort and never raises into the request path (parent,
2026-12-05).
"""
import datetime as dt
import logging
import traceback

log = logging.getLogger("zuhoor.debug")


def record_error(exc: BaseException, *, where: str = "", path: str = "",
                 method: str = "", user: str = "", extra: str = "") -> int | None:
    """Store one error row; returns its id (None when storing failed)."""
    try:
        from app.db.session import SessionLocal
        from app.db.models import DebugError

        tb = "".join(traceback.format_exception(type(exc), exc, exc.__traceback__))
        row = DebugError(
            ts=dt.datetime.utcnow(),
            where=(where or "")[:120],
            path=(path or "")[:300],
            method=(method or "")[:10],
            user_email=(user or "")[:320],
            exc_type=type(exc).__name__[:120],
            exc_message=str(exc)[:2000],
            stack=tb[-4000:],
            extra=(extra or "")[:500],
        )
        s = SessionLocal()
        try:
            s.add(row)
            s.commit()
            s.refresh(row)
            rid = row.id
        finally:
            s.close()
        log.error("%s failed: %s: %s (debug_errors #%s)", where or "request",
                  type(exc).__name__, exc, rid)
        return rid
    except Exception as e:  # noqa: BLE001 - diagnostics must never break a request
        log.error("could not store debug error (%s: %s)", type(e).__name__, e)
        return None

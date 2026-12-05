"""Read errors from inside the app instead of from the hosting dashboard.

Render's log screen kept returning an empty viewer, so a failing request could
not be diagnosed from outside. Every handled exception now leaves a row in
debug_errors: when, where, the exception type and text, and the top of the
stack. Writing is best-effort and never raises into the request path (parent,
2026-12-05).
"""
import datetime as dt
import functools
import inspect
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


def record_errors(where: str = "", path_attr: str = "request"):
    """Decorator: store any exception escaping a route, then re-raise so the
    normal handler still answers. Covers the code *before* a route's own
    try/except (context building, lookups) as well (parent, 2026-12-05)."""
    def deco(fn):
        def _meta(args, kwargs):
            request = kwargs.get(path_attr) or next(
                (a for a in args if hasattr(a, "url") and hasattr(a, "method")), None)
            path = getattr(getattr(request, "url", None), "path", "")
            method = getattr(request, "method", "")
            user = ""
            try:
                from app.web import auth
                user = (auth.current_user(request) or "") if request else ""
            except Exception:  # noqa: BLE001
                user = ""
            return path, method, user

        if inspect.iscoroutinefunction(fn):
            @functools.wraps(fn)
            async def wrapper(*a, **kw):
                try:
                    return await fn(*a, **kw)
                except Exception as e:
                    path, method, user = _meta(a, kw)
                    record_error(e, where=where, path=path, method=method, user=user)
                    raise
            return wrapper

        @functools.wraps(fn)
        def wrapper(*a, **kw):
            try:
                return fn(*a, **kw)
            except Exception as e:
                path, method, user = _meta(a, kw)
                record_error(e, where=where, path=path, method=method, user=user)
                raise
        return wrapper
    return deco

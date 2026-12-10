"""Advance a running crawl a little, on ordinary inbound traffic.

Render Free sleeps the web service after ~15 minutes without a request, and a
crawl thread inside the process dies with it. Instead of depending on a
scheduler outside Render, every request is an opportunity: once the response
is on its way, one short tick runs in a background thread - a few pages, save
the frontier, return. No traffic, no tick; and no visitor ever waits for one,
because the tick starts after the response is handed back.

Guards: at most one tick in flight in this process, and at most one every
CRAWL_TICK_COOLDOWN_S seconds (60 by default, env-tunable).
"""
from __future__ import annotations

import json
import logging
import threading
import time

log = logging.getLogger(__name__)

_IN_FLIGHT = False
# -inf, not 0: time.monotonic() is small on a freshly booted host, and a 0
# start would make the very first tick wait a whole cooldown on a new process.
_LAST_START = float("-inf")
_GUARD = threading.Lock()


def enabled() -> bool:
    from app.config import get_settings
    return bool(getattr(get_settings(), "crawl_autotick_enabled", True))


def cooldown_s() -> float:
    from app.config import get_settings
    try:
        v = float(getattr(get_settings(), "crawl_tick_cooldown_s", 60) or 60)
    except Exception:  # noqa: BLE001 - a bad env value must not stop the app
        v = 60.0
    return max(10.0, v)


def pages_per_tick() -> int:
    from app.config import get_settings
    try:
        return max(1, int(getattr(get_settings(), "crawl_tick_pages", 8) or 8))
    except Exception:  # noqa: BLE001
        return 8


def kick() -> bool:
    """Ask for one tick. True when a thread was started.

    Called after a response has been produced, so it never blocks a visitor and
    never raises: a failure here must not turn a good page into an error.
    """
    global _IN_FLIGHT, _LAST_START
    try:
        if not enabled():
            return False
        now = time.monotonic()
        if _IN_FLIGHT or (now - _LAST_START) < cooldown_s():
            return False
        with _GUARD:
            if _IN_FLIGHT or (now - _LAST_START) < cooldown_s():
                return False
            _IN_FLIGHT = True
            _LAST_START = now
        try:
            threading.Thread(target=_run_once, daemon=True,
                             name="crawl-autotick").start()
        except Exception:  # noqa: BLE001
            _IN_FLIGHT = False
            return False
        return True
    except Exception:  # noqa: BLE001
        return False


def _run_once() -> None:
    global _IN_FLIGHT
    try:
        from app.db.session import SessionLocal
        from app.core.crawler.tick import tick_once
        db = SessionLocal()
        try:
            # A row that is claimed and doing nothing is not "busy": close it
            # first, so the tick below can pick up work that is actually alive.
            try:
                from app.core.crawler.tick import close_stalled
                close_stalled(db)
            except Exception:  # noqa: BLE001 - the sweep must never stop a tick
                pass
            # With the worker as the runner the web never claims or crawls -
            # tick_once refuses - but the sweep still has to run here: the
            # worker only wakes on an enqueue, so an orphaned 'claimed' row
            # would hold the project's one-running-run index with nothing
            # alive to close it (project 21, run 66, 2026-12-10).
            try:
                from app.config import get_settings as _gs
                if (getattr(_gs(), "crawl_runner", "thread") or "thread").strip().lower() == "worker":
                    print("AUTOTICK " + json.dumps({"processed": 0, "skipped": True,
                                                    "reason": "runner=worker"},
                                                   ensure_ascii=False), flush=True)
                    return
            except Exception:  # noqa: BLE001 - never break the sweep over a setting
                pass
            out = tick_once(db, pages=pages_per_tick())
        finally:
            db.close()
        # stdout, not only log.info: Render's log stream carries uvicorn's
        # lines and our error-level records, and the app's own INFO lines never
        # reach it - so a tick was invisible in production (parent, 2026-12-10).
        print("AUTOTICK " + json.dumps(_summary(out), ensure_ascii=False),
              flush=True)
    except Exception:  # noqa: BLE001 - never let a tick break anything
        log.warning("auto-tick failed", exc_info=True)
    finally:
        _IN_FLIGHT = False


_SUMMARY_KEYS = ("processed", "remaining", "done", "run_id", "pages_count",
                 "cap", "handed_back", "skipped", "reason", "audit", "idle",
                 "busy")


def _summary(out: dict) -> dict:
    return {k: out[k] for k in _SUMMARY_KEYS if k in out}


def reset_for_tests() -> None:
    global _IN_FLIGHT, _LAST_START
    with _GUARD:
        _IN_FLIGHT = False
        _LAST_START = float("-inf")

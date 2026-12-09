"""Sliding-window attempt limiter for sign-in surfaces (in-memory, one worker).

Keys are folded (lowercased email, client IP). A restart clears it, which is
acceptable for brute-force throttling on a single free-tier instance."""
import os
import threading
import time

WINDOW_S = 15 * 60
_lock = threading.Lock()
_hits: dict[str, list[float]] = {}


def _prune(key: str, now: float) -> list[float]:
    arr = [t for t in _hits.get(key, ()) if now - t < WINDOW_S]
    if arr:
        _hits[key] = arr
    else:
        _hits.pop(key, None)
    return arr


def blocked(kind: str, *ids: str, limit: int = 10) -> bool:
    """True when any id already has `limit` recorded hits in the window."""
    now = time.time()
    with _lock:
        return any(len(_prune(f"{kind}:{i}", now)) >= limit for i in ids if i)


def record(kind: str, *ids: str) -> int:
    """Record one hit for each id; returns the highest count (for delays)."""
    now = time.time()
    top = 0
    with _lock:
        if len(_hits) > 20000:  # memory guard
            _hits.clear()
        for i in ids:
            if not i:
                continue
            k = f"{kind}:{i}"
            arr = _prune(k, now)
            arr.append(now)
            _hits[k] = arr
            top = max(top, len(arr))
    return top


def delay_for(count: int) -> float:
    """Progressive pause after the 3rd failure: 1s, 2s (capped; sync handlers hold a thread)."""
    return 0.0 if count < 3 else float(min(count - 2, 2))


def reset() -> None:
    with _lock:
        _hits.clear()

# --- REM competitor teardown: one run a minute, twenty a day -----------------
# The teardown shells out to a node tool that fetches a stranger's site, so it
# gets its own two windows on top of the sign-in limiter (Ahmed, 2026-12-08).
REM_GAP_S = int(os.environ.get("REM_GAP_S", "60"))
REM_DAY_LIMIT = int(os.environ.get("REM_DAILY_CAP", "20"))
_rem_lock = threading.Lock()
_rem_last: dict[str, float] = {}
_rem_day: dict[str, list[float]] = {}


def rem_allowed(key: str) -> tuple[bool, str]:
    """(allowed, reason). reason is "" when allowed."""
    now = time.time()
    with _rem_lock:
        last = _rem_last.get(key, 0.0)
        if now - last < REM_GAP_S:
            return False, "too_soon"
        day = [t for t in _rem_day.get(key, ()) if now - t < 86400]
        _rem_day[key] = day
        if len(day) >= REM_DAY_LIMIT:
            return False, "daily_cap"
    return True, ""


def rem_record(key: str) -> None:
    now = time.time()
    with _rem_lock:
        if len(_rem_day) > 5000:  # memory guard
            _rem_day.clear()
            _rem_last.clear()
        _rem_last[key] = now
        _rem_day.setdefault(key, []).append(now)


def rem_reset() -> None:
    with _rem_lock:
        _rem_last.clear()
        _rem_day.clear()

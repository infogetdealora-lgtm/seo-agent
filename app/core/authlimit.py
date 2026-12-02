"""Sliding-window attempt limiter for sign-in surfaces (in-memory, one worker).

Keys are folded (lowercased email, client IP). A restart clears it, which is
acceptable for brute-force throttling on a single free-tier instance."""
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

"""In-memory crawl phase progress (one worker). Lets the UI show an honest
'checking links 40/155' instead of a bar stuck at 99% while the polite
link-probe pass runs after the page crawl."""
import threading
import time

_lock = threading.Lock()
_phase: dict[int, dict] = {}


def set_links(run_id: int, done: int, total: int) -> None:
    with _lock:
        _phase[run_id] = {"phase": "links", "done": done, "total": total, "t": time.time()}
        if len(_phase) > 200:
            for k in sorted(_phase, key=lambda k: _phase[k]["t"])[:100]:
                _phase.pop(k, None)


def get(run_id: int) -> dict | None:
    with _lock:
        p = _phase.get(run_id)
    if p and time.time() - p["t"] < 600:
        return dict(p)
    return None


def clear(run_id: int) -> None:
    with _lock:
        _phase.pop(run_id, None)

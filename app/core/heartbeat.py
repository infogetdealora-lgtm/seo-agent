"""Run heartbeat: a liveness beat every HEARTBEAT_SECONDS while a crawl/audit
thread works on a run, so the watchdog can fail a run after ~2 minutes of
silence (dead worker / restarted dyno) instead of 10.

A beat thread alone would hide a hung worker (it would beat forever), so the
beat is bounded by real progress: the worker calls progress(run_id) at every
batch / audit phase / probe target, and the beat stops once there has been no
progress for HANG_CAP_SECONDS. After that the watchdog's silence rule fires.
"""
import contextlib
import datetime as dt
import threading
import time

HEARTBEAT_SECONDS = 15
HANG_CAP_SECONDS = 600  # no progress for 10 min -> stop beating, watchdog kills

_progress: dict[int, float] = {}
_live: set[int] = set()  # runs with an open heartbeat in THIS process
_lock = threading.Lock()


def is_live(run_id) -> bool:
    """True while a heartbeat context for this run is open in this process.

    A row can look silent and still have a thread working on it (between
    beats, or inside a slow batch). A verdict written over such a row strands
    the crawl: the audit gate in job.py only starts for a 'running' row, so
    the pages get crawled and never checked (Fathi, 2026-12-05)."""
    if run_id is None:
        return False
    with _lock:
        return run_id in _live


def progress(run_id) -> None:
    """Worker-side: record real forward progress (cheap, no DB)."""
    if run_id is None:
        return
    with _lock:
        _progress[run_id] = time.monotonic()


def _beat_once(run_id: int) -> None:
    from app.db.session import SessionLocal
    from app.db.models import CrawlRun
    s = SessionLocal()
    try:
        s.query(CrawlRun).filter(CrawlRun.id == run_id,
                                 CrawlRun.status == "running").update(
            {"last_activity_at": dt.datetime.utcnow()},
            synchronize_session=False)
        s.commit()
    finally:
        s.close()


@contextlib.contextmanager
def run_heartbeat(run_id, interval: float = HEARTBEAT_SECONDS,
                  hang_cap: float = HANG_CAP_SECONDS):
    """Beat last_activity_at every `interval` s while the with-block runs."""
    if run_id is None:
        yield
        return
    stop = threading.Event()
    progress(run_id)
    with _lock:
        _live.add(run_id)

    def _loop():
        while not stop.wait(interval):
            with _lock:
                last = _progress.get(run_id, 0.0)
            if time.monotonic() - last > hang_cap:
                continue  # hung worker: stay silent so the watchdog fires
            try:
                _beat_once(run_id)
            except Exception:
                pass  # a failed beat must never break the crawl

    t = threading.Thread(target=_loop, daemon=True, name=f"hb-{run_id}")
    t.start()
    try:
        yield
    finally:
        stop.set()
        with _lock:
            _progress.pop(run_id, None)
            _live.discard(run_id)

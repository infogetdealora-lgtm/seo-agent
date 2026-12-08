"""In-memory crawl phase progress (one worker). Lets the UI show an honest
'checking links 40/155' instead of a bar stuck at 99% while the polite
link-probe pass runs after the page crawl."""
import json
import threading
import time

_lock = threading.Lock()
_phase: dict[int, dict] = {}


# ------------------------------------------------------------ persistence
# The scan may run in a different process from the one that answers the screen
# (the worker service). The store stays in memory for the 1.5s poll, and every
# change is also written to the run row, throttled, on its own session: the
# crawl's own session is mid-transaction and must not be touched from here.
_PERSIST_EVERY_S = 2.0
_last_write: dict[int, float] = {}
_LOADING: set[int] = set()


def _mem_snapshot(run_id):
    """The live state, memory only. Never reads the database."""
    if run_id is None:
        return None
    with _runs_lock:
        st = _runs.get(run_id)
        if not st:
            return None
        checks = [dict(c) for c in st["checks"]]
        return {"stage": st["stage"], "page_done": st["page_done"],
                "page_total": st["page_total"], "checks": checks,
                "checks_done": sum(1 for c in checks if c["state"] == DONE),
                "checks_failed": sum(1 for c in checks if c["state"] == FAILED),
                "checks_skipped": sum(1 for c in checks if c["state"] == SKIPPED),
                "checks_skipped_time": sum(1 for c in checks
                                           if c["state"] == SKIPPED_TIME),
                "checks_waiting": sum(1 for c in checks if c["state"] == WAITING),
                "checks_skipped_visual": sum(1 for c in checks
                                             if c["state"] == SKIPPED_VISUAL),
                "budget_s": st.get("budget_s", 0),
                "checks_total": len(checks)}


_PENDING: "queue.Queue[int]" = None  # type: ignore[assignment]
_WRITER = {"thread": None}


def _writer_loop(q) -> None:
    """One connection, one thread, writes the latest state per run id.

    The write must not happen on the scan's own thread: that thread is inside a
    transaction that already holds this row (the heartbeat updates it), so a
    second connection asking for the same row blocks until the scan commits —
    and the scan is waiting for the write. That is a deadlock, and it is how
    the first local run of this feature hung: the crawl stopped at page 0 with
    the run still reading "running".
    """
    while True:
        run_id = q.get()
        if run_id is None:
            return
        try:
            snap = _mem_snapshot(run_id)
            if snap is None:
                continue
            phase = get(run_id)
            if phase:
                snap["links"] = phase
            from app.db.session import SessionLocal
            from app.db.models import CrawlRun
            s = SessionLocal()
            try:
                (s.query(CrawlRun).filter(CrawlRun.id == run_id)
                 .update({"live_checks": json.dumps(snap, ensure_ascii=False)},
                         synchronize_session=False))
                s.commit()
            finally:
                s.close()
            _last_write[run_id] = time.time()
        except Exception:  # noqa: BLE001 - progress must never break a scan
            pass
        finally:
            q.task_done()


def _persist(run_id, force: bool = False) -> None:
    """Hand the current state to the writer thread. Never touches the database."""
    global _PENDING
    if run_id is None:
        return
    now = time.time()
    if not force and now - _last_write.get(run_id, 0) < _PERSIST_EVERY_S:
        return
    if _PENDING is None:
        import queue as _q
        _PENDING = _q.Queue()
    th = _WRITER.get("thread")
    if th is None or not th.is_alive():
        import threading as _th
        th = _th.Thread(target=_writer_loop, args=(_PENDING,), daemon=True,
                        name="progress-writer")
        _WRITER["thread"] = th
        th.start()
    _last_write[run_id] = now
    _PENDING.put(run_id)


def flush(timeout_s: float = 5.0) -> bool:
    """Wait for the writer to drain. For tests and for a clean shutdown."""
    if _PENDING is None:
        return True
    done = threading.Event()

    def _wait():
        _PENDING.join()
        done.set()

    threading.Thread(target=_wait, daemon=True).start()
    return done.wait(timeout_s)


def _shared() -> bool:
    """Is the scan running in another process? Then the row is the source.

    With the thread runner the store is this process's memory and the row is
    only a restart checkpoint, so reading it back here would answer for a run
    this process never saw (two runs can share an id across databases).
    """
    try:
        from app.config import get_settings
        return (getattr(get_settings(), "crawl_runner", "thread") or "thread"
                ).strip().lower() == "worker"
    except Exception:  # noqa: BLE001
        return False


def load(run_id) -> bool:
    """Fill memory from the run row. True when something was there."""
    if run_id is None or run_id in _LOADING or not _shared():
        return False
    try:
        from app.db.session import SessionLocal
        from app.db.models import CrawlRun
        s = SessionLocal()
        try:
            row = s.get(CrawlRun, run_id)
            blob = getattr(row, "live_checks", None) if row is not None else None
        finally:
            s.close()
    except Exception:  # noqa: BLE001
        return False
    if not blob:
        return False
    try:
        data = json.loads(blob) if isinstance(blob, str) else blob
    except (TypeError, ValueError):
        return False
    if not isinstance(data, dict):
        return False
    _LOADING.add(run_id)
    try:
        restore(run_id, data)
        links = data.get("links")
        if isinstance(links, dict):
            with _lock:
                _phase[run_id] = links
    finally:
        _LOADING.discard(run_id)
    return True


def set_links(run_id: int, done: int, total: int) -> None:
    """The link probe reports its own pass. Several probe checks each run their
    own pass and each restarts the counter at 0, so the pass index is kept: the
    bar is weighted per pass and never walks backwards (measured live
    2026-12-07: 87% dropped to 62% when the second pass began)."""
    with _lock:
        prev = _phase.get(run_id) or {}
        idx = int(prev.get("idx") or 0)
        if done < int(prev.get("done") or 0):
            idx += 1
        _phase[run_id] = {"phase": "links", "done": done, "total": total,
                          "idx": idx, "t": time.time()}
        if len(_phase) > 200:
            for k in sorted(_phase, key=lambda k: _phase[k]["t"])[:100]:
                _phase.pop(k, None)
    # The link pass reports per target (tens of calls, not thousands), so this
    # one is written straight through: it is the phase the screen shows 99% on.
    _persist(run_id, force=True)


def get(run_id: int) -> dict | None:
    with _lock:
        p = _phase.get(run_id)
    if p and time.time() - p["t"] < 600:
        return dict(p)
    if load(run_id):
        with _lock:
            p = _phase.get(run_id)
        if p and time.time() - p["t"] < 600:
            return dict(p)
    return None


def clear(run_id: int) -> None:
    with _lock:
        _phase.pop(run_id, None)


# ---------------------------------------------------------------- checklist
# The live checklist Ahmed asked for (2026-12-05): every registered check by
# its Arabic name with a state, plus "page X of Y". Same in-memory pattern as
# the link probe above — one process, one crawl thread, the status endpoint
# reads it. Nothing here touches the database: the screen polls every 1.5s and
# the DB is the thing we are trying not to hammer.
PENDING, RUNNING, DONE, FAILED, SKIPPED = "pending", "running", "done", "failed", "skipped"
# A check the clock stopped is not the same as one we chose not to run: the
# screen said «23 اتخطى» and nobody could tell whether the scan was too slow
# or the check did not apply (Ahmed, item 76, 2026-12-05).
SKIPPED_TIME = "skipped_time"
# The browser pass has its own allowance after the text checks. A visual check
# that the clock stopped is not a text check that ran out of the audit budget:
# the screen said «23 بسبب الوقت» for 6 text + 17 browser and read like the
# whole audit gave up (Fathi, item 76, 2026-12-05).
SKIPPED_VISUAL = "skipped_visual"
# A check that is queued behind a later phase. It is not running yet, so the
# live counter must not count it as anything: 17 visual checks sat at pending
# through the whole text audit and the screen read 45/6 while the final answer
# was 45/23 (Fathi, item 76, 2026-12-05).
WAITING = "waiting"

_runs: dict[int, dict] = {}
_runs_lock = threading.Lock()
_RUNS_MAX = 60


def _trim_runs() -> None:
    if len(_runs) <= _RUNS_MAX:
        return
    for k in sorted(_runs, key=lambda k: _runs[k]["t"])[: max(1, _RUNS_MAX // 2)]:
        _runs.pop(k, None)


def init_run(run_id, checks) -> None:
    """checks: [(check_id, title_ar, title_en)]. Idempotent per run."""
    if run_id is None:
        return
    with _runs_lock:
        cur = _runs.get(run_id)
        if cur and cur.get("checks"):
            cur["t"] = time.time()
            return
        _runs[run_id] = {
            "stage": "crawl", "page_done": 0, "page_total": 0,
            "checks": [{"id": cid, "ar": ar, "en": en, "state": PENDING,
                        "n": 0, "err": ""} for cid, ar, en in checks],
            "t": time.time(),
        }
        _trim_runs()
    _persist(run_id, force=True)


def crawl(run_id, done: int, total: int) -> None:
    if run_id is None:
        return
    with _runs_lock:
        st = _runs.get(run_id)
        if not st:
            return
        st["stage"] = "crawl"
        st["page_done"] = int(done)
        st["page_total"] = int(total)
        st["t"] = time.time()
    _persist(run_id)


def audit_start(run_id, pages: int) -> None:
    if run_id is None:
        return
    with _runs_lock:
        st = _runs.get(run_id)
        if not st:
            return
        st["stage"] = "audit"
        st["page_done"] = int(pages)
        st["page_total"] = int(pages)
        st["t"] = time.time()
    _persist(run_id, force=True)


def _set(run_id, check_id, **kw) -> None:
    if run_id is None:
        return
    with _runs_lock:
        st = _runs.get(run_id)
        if not st:
            return
        for c in st["checks"]:
            if c["id"] == check_id:
                # A check that finished stays finished: a resumed audit must not
                # push «خلص» back to «متخطى» when a later phase cannot run it
                # (Fathi, item 78, 2026-12-06).
                if c["state"] == DONE and kw.get("state") not in (None, DONE):
                    break
                c.update(kw)
                break
        st["t"] = time.time()
    # A check changing state is the thing the screen reads, so it is written
    # now, not on the next throttle window: a throttled state change is how the
    # bar showed 0 done over a scan that had already finished 35 checks.
    _persist(run_id, force=True)


def check_start(run_id, check_id) -> None:
    _set(run_id, check_id, state=RUNNING)


def check_done(run_id, check_id, n: int = 0) -> None:
    _set(run_id, check_id, state=DONE, n=int(n))


def check_fail(run_id, check_id, err: str = "") -> None:
    _set(run_id, check_id, state=FAILED, err=(err or "")[:200])


def check_skip(run_id, check_id, reason: str = "") -> None:
    """A check that never ran because the phase ran out of time.

    It is not 'done' and it is not 'failed': the scan did not judge it at all,
    and calling it failed put a ⚠️ next to a check that had no error and made
    the run look finished (Ahmed, 2026-12-05)."""
    _set(run_id, check_id, state=SKIPPED, err=(reason or "")[:200])


def check_skip_time(run_id, check_id, reason: str = "") -> None:
    """A check the clock stopped: it never ran, and time is the reason.

    Kept apart from check_skip so the counter can say «متخطى بسبب الوقت»
    instead of a bare «متخطى» that reads like the check did not apply."""
    _set(run_id, check_id, state=SKIPPED_TIME, err=(reason or "")[:200])


def check_skip_visual(run_id, check_id, reason: str = "") -> None:
    """A browser check the visual allowance stopped: not the audit budget."""
    _set(run_id, check_id, state=SKIPPED_VISUAL, err=(reason or "")[:200])


def budget(run_id, seconds) -> None:
    """The wall-clock ceiling the audit actually ran under, for the screen."""
    if run_id is None:
        return
    with _runs_lock:
        st = _runs.get(run_id)
        if st:
            st["budget_s"] = int(float(seconds or 0))
            st["t"] = time.time()
    _persist(run_id)


def check_waiting(run_id, check_id, note: str = "") -> None:
    """Queued for a later phase (the browser pass runs after the text checks)."""
    _set(run_id, check_id, state=WAITING, err=(note or "")[:200])


def finish(run_id) -> None:
    if run_id is None:
        return
    with _runs_lock:
        st = _runs.get(run_id)
        if st:
            st["stage"] = "done"
            st["t"] = time.time()
    _persist(run_id, force=True)


def snapshot(run_id):
    """Copy of the live state, or None when this run never reported.

    Memory first (the process running the scan), then the run row: with the
    scan in a separate worker process the API process has nothing in memory,
    and a blank screen over a running scan is the bug this replaces.
    """
    if run_id is None:
        return None
    snap = _mem_snapshot(run_id)
    if snap is None and load(run_id):
        snap = _mem_snapshot(run_id)
    return snap


def saved_from(row) -> dict | None:
    """The checklist a run persisted on its own row before a restart, or None."""
    blob = getattr(row, "live_checks", None)
    if not blob:
        return None
    try:
        data = json.loads(blob) if isinstance(blob, str) else blob
    except (TypeError, ValueError):
        return None
    if isinstance(data, dict) and data.get("checks"):
        return data
    return None


def restore(run_id, saved) -> bool:
    """Put a run's persisted checklist back into the live store.

    The checklist lives in this process's memory, so every restart (a deploy, a
    crash, a recycled free dyno) emptied it and init_run rebuilt it all-pending:
    the screen went from «35 خلصوا» back to «68 مستنيين» with the page counter at
    0/0 while the run row still said 1000 pages, then climbed again from zero
    (Fathi, item 78, 2026-12-06). Nothing here moves a check backwards.
    """
    if run_id is None or not saved:
        return False
    checks = saved.get("checks") or []
    if not checks:
        return False
    with _runs_lock:
        cur = _runs.get(run_id) or {}
        old = {c["id"]: c for c in (cur.get("checks") or [])}
        rows = []
        for c in checks:
            row = {"id": c.get("id"),
                   "ar": c.get("ar") or "", "en": c.get("en") or "",
                   "state": c.get("state") or PENDING,
                   "n": int(c.get("n") or 0), "err": c.get("err") or ""}
            live = old.get(row["id"])
            if live and live["state"] == DONE and row["state"] != DONE:
                row = live            # a finished check is never un-finished
            elif live and live["state"] in (DONE, FAILED) and row["state"] == PENDING:
                row = live
            rows.append(row)
        stage = saved.get("stage") or "crawl"
        if cur.get("stage") == "done":
            stage = "done"
        _runs[run_id] = {
            "stage": stage,
            "page_done": max(int(saved.get("page_done") or 0),
                             int(cur.get("page_done") or 0)),
            "page_total": (int(saved.get("page_total") or 0)
                           or int(cur.get("page_total") or 0)),
            "checks": rows,
            "budget_s": int(saved.get("budget_s") or cur.get("budget_s") or 0),
            "t": time.time(),
        }
        _trim_runs()
    return True


def clear_run(run_id) -> None:
    with _runs_lock:
        _runs.pop(run_id, None)

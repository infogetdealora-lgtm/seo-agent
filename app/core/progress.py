"""In-memory crawl phase progress (one worker). Lets the UI show an honest
'checking links 40/155' instead of a bar stuck at 99% while the polite
link-probe pass runs after the page crawl."""
import json
import threading
import time

_lock = threading.Lock()
_phase: dict[int, dict] = {}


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


def get(run_id: int) -> dict | None:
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


def snapshot(run_id):
    """Copy of the live state, or None when this run never reported."""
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

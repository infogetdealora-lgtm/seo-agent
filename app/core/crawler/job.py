"""One place that runs a crawl + audit job in a background thread.

Extracted from routes.start_crawl so the startup auto-resume can relaunch an
interrupted run with exactly the same code path (parent, 2026-12-05: a deploy
killed a scan at 132/500 and the user had to click resume)."""
import contextlib
import datetime as dt
import logging
import threading

from sqlalchemy import and_, or_

from app.config import get_settings

log = logging.getLogger(__name__)


# Written into run.frontier the moment the crawl phase is over. A deploy that
# kills the audit then resumes straight into the audit: before this, the resume
# re-queued every link of every stored page and the crawl "continued" behind a
# screen that already said "analyzing" (Fathi, item 75, 2026-12-05).
AUDIT_MARK = "__audit_phase__"


def in_audit_phase(run) -> bool:
    fr = list(run.frontier or []) if run is not None else []
    return bool(fr) and fr[-1] == AUDIT_MARK


def _close_run_done(session, run) -> None:
    """The audit returned, so the run is done.

    A watchdog verdict on a run whose thread really died still sticks (Kareem
    note 4), but a stale failed/__interrupted__ written by a page render while
    this audit was running must not: run 41 finished all 68 checks, was left
    reading failed, and its report was never built (Fathi, 2026-12-05)."""
    from sqlalchemy import case
    from app.db.models import CrawlRun
    # A budget marker stays: the scan is finished, but some checks never ran,
    # and the screen must keep saying "incomplete" instead of "complete"
    # (item 76). Only the stale interrupted verdict is cleared.
    keep = case((CrawlRun.error.in_(("__audit_budget__", "__audit_memory__", "__time_budget__")),
                 CrawlRun.error), else_=None)
    changed = (session.query(CrawlRun)
     .filter(CrawlRun.id == run.id,
             or_(CrawlRun.status == "running",
                 and_(CrawlRun.status == "failed",
                      CrawlRun.error == "__interrupted__")))
     .update({"status": "done", "error": keep,
              "finished_at": dt.datetime.utcnow(),
              "last_activity_at": dt.datetime.utcnow()},
             synchronize_session=False))
    if changed:
        from app.core import notify
        notify.notify_scan_done(session, run, base_url=_public_base())


def _public_base() -> str:
    """The public origin for links inside the email: Render sets this."""
    import os
    return os.environ.get("RENDER_EXTERNAL_URL",
                          "https://seo-agent-yq46.onrender.com").rstrip("/")


def _chunk_pages(cap: int) -> int:
    """How many pages one job may fetch.

    A free instance is not guaranteed to stay up for a long crawl, so the work
    is cut into pieces that each finish in a few minutes and hand the frontier
    to the next job (parent, 2026-12-12). The cap the plan gave the user stays
    on the run row, so the scan still stops at its real ceiling.
    """
    import os
    try:
        chunk = int(os.environ.get("CRAWL_CHUNK_PAGES", "10") or 10)
    except ValueError:
        chunk = 10
    return max(1, min(int(cap or chunk), chunk))


def _crawl_when_free(session, proj, cap, s, rrun, wait_s: int | None = None):
    """Wait for the crawl slot (the queue), then crawl. Never raises CrawlBusy
    into the caller unless the wait itself runs out."""
    import time as _t
    from app.core.crawler.crawl import run_crawl, CrawlBusy
    from app.core.crawler.cap import time_budget
    wait_s = int(getattr(s, "crawl_queue_wait_s", 1800) if wait_s is None else wait_s)
    deadline = _t.monotonic() + max(0, wait_s)
    while True:
        try:
            return run_crawl(session, proj, max_pages=_chunk_pages(cap),
                             rps=s.crawl_rate_limit_rps,
                             workers=int(getattr(s, "crawl_workers", 2)),
                             time_budget_s=time_budget(session, proj, manual=True, pages=cap),
                             resume_run=rrun, finalize=False,
                             # the chunk is how much this job fetches; the
                             # pace is still the whole scan's promise to the site
                             pace_pages=cap)
        except CrawlBusy as e:
            if _t.monotonic() >= deadline:
                log.warning("crawl slot: gave up waiting after %ss (%s)", wait_s, e)
                raise
            log.warning("crawl slot busy (%s): retrying in 5s, %.0fs left",
                        e, deadline - _t.monotonic())
            _t.sleep(5)


def _pages_at(run_id: int | None) -> int | None:
    """Pages this run had stored when the job started.

    The number a chunk is measured against: a chunk that leaves it unchanged
    did not crawl, whatever its log says."""
    if not run_id:
        return None
    from app.db.session import SessionLocal
    from app.db.models import CrawlRun
    session = SessionLocal()
    try:
        run = session.get(CrawlRun, run_id)
        return int(run.pages_count or 0) if run is not None else None
    except Exception:  # noqa: BLE001 - measuring must never fail a job
        return None
    finally:
        session.close()


def run_crawl_job(pid: int, cap: int, resume_id: int | None = None) -> None:
    """Crawl (+ audit) one project, keeping the service awake while it runs."""
    with _keep_awake():
        started = _pages_at(resume_id)
        try:
            _run_crawl_job(pid, cap, resume_id)
        finally:
            _auto_resume(pid, cap, resume_id, pages_at_start=started)


def _run_crawl_job(pid: int, cap: int, resume_id: int | None = None) -> None:
    """Crawl (+ audit) one project in this thread. Never raises."""
    from app.db.session import SessionLocal
    from app.db.models import CrawlRun, Project
    from app.core.crawler.crawl import run_crawl, CrawlBusy
    from app.core.audit.runner import run_audit
    from app.core.heartbeat import run_heartbeat
    from app.core.errors import safe_error
    from app.core.crawler.cap import time_budget

    s = get_settings()
    session = SessionLocal()
    try:
        proj = session.get(Project, pid)
        if not proj:
            return
        rrun = session.get(CrawlRun, resume_id) if resume_id else None
        # A scan that arrives while another one holds the single crawl slot
        # waits for it instead of failing: on the live build the gate turned a
        # second user's scan into status=failed in 13 seconds (2026-12-05).
        if in_audit_phase(rrun):
            run = rrun  # the crawl already finished: no second crawl behind the audit
            run.status = "running"
            run.error = None
            run.finished_at = None
            session.commit()
            try:
                from app.core import progress as _pg
                from app.core.audit.base import REGISTRY as _REG
                from app.core.audit import checks as _checks  # noqa: F401
                _pg.init_run(run.id, [(cid, c.title_ar, c.title_en) for cid, c in _REG.items()])
                # this run already measured checks before the restart: put them
                # back instead of showing a fresh «68 مستنيين» (item 78)
                _pg.restore(run.id, _pg.saved_from(run))
            except Exception:  # noqa: BLE001
                pass
        else:
            run = _crawl_when_free(session, proj, cap, s, rrun)
        # The crawl's own verdict decides whether the audit runs. Keying this
        # on run.status meant a watchdog/sweep verdict written while the thread
        # was alive skipped the audit entirely: 1000 pages crawled, 0 checks
        # (Fathi, 2026-12-05).
        if getattr(run, "_crawl_outcome", None) != "failed" and run.status == "failed":
            (session.query(CrawlRun)
             .filter(CrawlRun.id == run.id, CrawlRun.status == "failed")
             .update({"status": "running", "error": None, "finished_at": None},
                     synchronize_session=False))
            session.commit()
            session.refresh(run)
            log.warning("run %s: re-asserted running — the crawl phase finished, "
                        "so the failed verdict came from a writer that did not "
                        "know the thread was alive", run.id)
        # A chunk that stopped before the cap has more links to fetch: leave the
        # run running and let the next job continue, so the audit only runs on
        # the whole crawl (parent, 2026-12-12).
        left = [u for u in (run.frontier or []) if u != AUDIT_MARK]
        if run.status == "running" and left and (run.pages_count or 0) < int(cap or 0):
            run.last_activity_at = dt.datetime.utcnow()
            session.commit()
            log.info("run %s: chunk finished at %s pages, %s links left — next job continues",
                     run.id, run.pages_count, len(left))
            return
        if run.status == "running":  # crawl phase finished without error
            session.refresh(run)
            run.frontier = [u for u in (run.frontier or []) if u != AUDIT_MARK] + [AUDIT_MARK]
            run.last_activity_at = dt.datetime.utcnow()  # heartbeat: audit phase
            session.commit()
            try:
                with run_heartbeat(run.id):
                    run_audit(session, run, proj.base_url, mode="manual")
                # flip only after issues are committed (see _close_run_done)
                _close_run_done(session, run)
                session.commit()
                session.refresh(run)
                # audit finished: the mark goes, a later manual resume may crawl on
                run.frontier = [u for u in (run.frontier or []) if u != AUDIT_MARK]
                session.commit()
            except Exception as e:
                # Audit failure must never pin the run 'running' until the
                # watchdog: record the verdict (conditionally — a watchdog
                # flip still wins) with the real error for the UI.
                session.rollback()
                (session.query(CrawlRun)
                 .filter(CrawlRun.id == run.id,
                         or_(CrawlRun.status == "running",
                             and_(CrawlRun.status == "failed",
                                  CrawlRun.error == "__interrupted__")))
                 .update({"status": "failed", "error": safe_error(e, "manual crawl audit"),
                          "finished_at": dt.datetime.utcnow(),
                          "last_activity_at": dt.datetime.utcnow()},
                         synchronize_session=False))
                session.commit()
    except Exception as e:  # noqa: BLE001 - a background thread has no request
        from app.core.debuglog import record_error
        record_error(e, where="crawl job", path=f"/projects/{pid}", method="BG",
                     extra=f"resume_id={resume_id} cap={cap}")
        raise
    finally:
        session.close()


KEEP_AWAKE_EVERY_S = 60
AUTO_RESUME_MAX = 8


@contextlib.contextmanager
def _keep_awake():
    """Ping our own worker URL while a job runs, so the service stays up.

    A Render free instance is put to sleep when it sees no traffic, and a crawl
    sends none: two 40-page runs died at 28 pages, fifteen to eighteen minutes
    in, with «أعيد تشغيل السيرفر / توقف النبضة» (measured 2026-12-12). One
    request a minute to our own public health URL is inbound traffic, which is
    what the platform watches.
    """
    import os
    # WORKER_URL is not always set on the worker itself, but Render gives every
    # service its own public URL in RENDER_EXTERNAL_URL, so the ping does not
    # depend on a variable someone has to remember to add (2026-12-12).
    base = (getattr(get_settings(), "worker_url", "")
            or os.environ.get("RENDER_EXTERNAL_URL", "")).rstrip("/")
    if not base:
        log.warning("keep-awake: no worker URL, the service can sleep mid-scan")
        yield
        return
    log.info("keep-awake: pinging %s/health every %ss", base, KEEP_AWAKE_EVERY_S)
    stop = threading.Event()

    def _beat():
        import httpx
        n = 0
        while not stop.wait(KEEP_AWAKE_EVERY_S):
            n += 1
            try:
                r = httpx.get(base + "/health", timeout=10)
                log.info("keep-awake: ping %s -> %s", n, r.status_code)
            except Exception as exc:  # noqa: BLE001 - a missed ping is not a job failure
                log.warning("keep-awake: ping %s failed: %s", n, exc.__class__.__name__)

    th = threading.Thread(target=_beat, daemon=True, name="keep-awake")
    th.start()
    try:
        yield
    finally:
        stop.set()


def _auto_resume(pid: int, cap: int, run_id: int | None,
                 pages_at_start: int | None = None) -> None:
    """Continue a run that stopped with links still on its frontier.

    A time budget, a dropped connection or a killed thread leaves the frontier
    full: relaunching is cheaper than asking the user to press resume, and the
    attempt counter keeps a broken site from becoming a loop (parent,
    2026-12-12).
    """
    if not run_id:
        return
    from app.db.session import SessionLocal
    from app.db.models import CrawlRun
    session = SessionLocal()
    left: list = []
    queued = False
    try:
        run = session.get(CrawlRun, run_id)
        if run is None:
            return
        left = [u for u in (run.frontier or []) if u != AUDIT_MARK]
        # A chunk that spent its own time budget before the page cap is not a
        # finished scan. Run 78 was closed 'done' with __time_budget__ at 10 of
        # 40 pages and the screen said «خلص», so the other three chunks never
        # ran (2026-12-12). A run that really finished has an empty frontier or
        # has reached the cap, and is left alone.
        chunk_cut = (run.status == "done"
                     and (run.error or "") == "__time_budget__"
                     and int(run.pages_count or 0) < int(cap or 0))
        if run.status == "done" and not chunk_cut:
            return
        if not left:
            return
        if (pages_at_start is not None and left
                and run.status in ("running", "queued")
                and int(run.pages_count or 0) <= int(pages_at_start)):
            # A job that fetched no new page is not a slow job, it is a stuck
            # one: run 79 ran five chunks at ~250 s each and stayed at 10 of 40
            # while the screen said «جارٍ» and the button stayed disabled
            # (parent, 2026-12-12). One honest verdict instead of a loop.
            run.status = "failed"
            run.error = "__stalled__"
            run.finished_at = dt.datetime.utcnow()
            run.last_activity_at = dt.datetime.utcnow()
            run.claimed_by = None
            run.lease_expires_at = None
            session.commit()
            log.warning("run %s: no page fetched (%s pages before and after) "
                        "with %s links left — failed __stalled__",
                        run_id, run.pages_count, len(left))
            return
        if int(run.resume_count or 0) >= AUTO_RESUME_MAX:
            # Out of chunks with pages still missing: an incomplete scan is a
            # FAILED scan, never a finished one. «خلص» on a 10-of-40 run is how
            # a partial number reaches the client as if it were real (parent,
            # 2026-12-12). The marker keeps the UI's incomplete wording.
            if run.status != "failed":
                run.status = "failed"
                run.error = "__time_budget__"
                run.finished_at = dt.datetime.utcnow()
                run.last_activity_at = dt.datetime.utcnow()
                session.commit()
                log.warning("run %s: %s of %s pages and no resumes left — failed",
                            run_id, run.pages_count, cap)
            return
        run.resume_count = int(run.resume_count or 0) + 1
        run.status = "running"
        run.error = None
        run.finished_at = None
        run.last_activity_at = dt.datetime.utcnow()
        session.commit()
        # Production runs CRAWL_RUNNER=worker: the next chunk goes back on the
        # queue, so it survives this process and shows up as queue_depth
        # instead of living in a thread nobody can see.
        if (getattr(get_settings(), "crawl_runner", "thread") or "thread").strip().lower() == "worker":
            from app.core.crawler import queue as _cq
            _cq.enqueue(session, pid, cap, resume_id=run_id)
            queued = True
    except Exception:  # noqa: BLE001 - never fail a finished job over this
        session.rollback()
        return
    finally:
        session.close()
    if not left:
        return
    if queued:
        log.warning("run %s: frontier still has %s links, queued the next chunk",
                    run_id, len(left))
        return
    log.warning("run %s: frontier still has %s links, relaunching", run_id, len(left))
    threading.Timer(3.0, launch_crawl_thread, args=(pid, cap, run_id)).start()


def launch_crawl_thread(pid: int, cap: int, resume_id: int | None = None) -> threading.Thread:
    th = threading.Thread(target=run_crawl_job, args=(pid, cap, resume_id), daemon=True)
    th.start()
    return th

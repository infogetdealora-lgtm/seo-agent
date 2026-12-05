"""One place that runs a crawl + audit job in a background thread.

Extracted from routes.start_crawl so the startup auto-resume can relaunch an
interrupted run with exactly the same code path (parent, 2026-12-05: a deploy
killed a scan at 132/500 and the user had to click resume)."""
import datetime as dt
import threading

from app.config import get_settings


def run_crawl_job(pid: int, cap: int, resume_id: int | None = None) -> None:
    """Crawl (+ audit) one project in this thread. Never raises."""
    from app.db.session import SessionLocal
    from app.db.models import CrawlRun, Project
    from app.core.crawler.crawl import run_crawl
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
        run = run_crawl(session, proj, max_pages=cap,
                        rps=s.crawl_rate_limit_rps,
                        workers=int(getattr(s, "crawl_workers", 6)),
                        time_budget_s=time_budget(session, proj),
                        resume_run=rrun, finalize=False)
        if run.status == "running":  # crawl phase finished without error
            session.refresh(run)
            run.last_activity_at = dt.datetime.utcnow()  # heartbeat: audit phase
            session.commit()
            try:
                with run_heartbeat(run.id):
                    run_audit(session, run, proj.base_url, mode="manual")
                # flip only after issues are committed — and only over
                # 'running' (Kareem note 4): a watchdog verdict must stick
                (session.query(CrawlRun)
                 .filter(CrawlRun.id == run.id, CrawlRun.status == "running")
                 .update({"status": "done",
                          "finished_at": dt.datetime.utcnow(),
                          "last_activity_at": dt.datetime.utcnow()},
                         synchronize_session=False))
                session.commit()
                session.refresh(run)
            except Exception as e:
                # Audit failure must never pin the run 'running' until the
                # watchdog: record the verdict (conditionally — a watchdog
                # flip still wins) with the real error for the UI.
                session.rollback()
                (session.query(CrawlRun)
                 .filter(CrawlRun.id == run.id, CrawlRun.status == "running")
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


def launch_crawl_thread(pid: int, cap: int, resume_id: int | None = None) -> threading.Thread:
    th = threading.Thread(target=run_crawl_job, args=(pid, cap, resume_id), daemon=True)
    th.start()
    return th

"""Published-code audit page + manual run (parent-approved design, 2026-12-03).

Read-only against the client site, so the page can be opened any time; the
manual run is the only write, and it refuses to start while a crawl is
running (the hard rule: never deploy or hammer the site mid-crawl) or while
another audit is still running.
"""
import datetime as dt
import threading

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy.orm import Session

from app import i18n
from app.db.models import CodeCheckRun, CrawlRun
from app.db.session import SessionLocal, get_db
from . import auth
from .routes import ctx, lang_of, owned_project, require_user, service_gate

router = APIRouter()


@router.get("/projects/{pid}/codes", response_class=HTMLResponse)
def codes_page(request: Request, pid: int, db: Session = Depends(get_db)):
    redir = require_user(request)
    if redir:
        return redir
    project = owned_project(db, pid, request)
    if not project:
        return RedirectResponse("/?notice=not_found", status_code=303)
    gate = service_gate(request, db, "svc_codes")
    if gate:
        return gate
    # Code audit is hidden from the product until the owner decides (coupon
    # wording does not belong in an SEO tool). Code and data stay untouched.
    return RedirectResponse(f"/projects/{pid}", status_code=303)
    from app.main import templates
    from app.core.codes import evidence, report
    run = (db.query(CodeCheckRun).filter_by(project_id=pid)
           .order_by(CodeCheckRun.id.desc()).first())
    digest = report.build_digest(db, project, run) if run else None
    running_crawl = bool(db.query(CrawlRun)
                         .filter_by(project_id=pid, status="running").first())
    return templates.TemplateResponse(request, "codes.html", ctx(
        request, db, project=project, run=run, digest=digest,
        running_crawl=running_crawl, stale_days=evidence.STALE_DAYS,
        escalate_days=evidence.ESCALATE_DAYS,
        page_title=i18n.t("codes.title", lang_of(request))))


@router.post("/projects/{pid}/codes/run")
def codes_run(request: Request, pid: int, db: Session = Depends(get_db)):
    if not auth.current_user(request):
        return RedirectResponse("/login", status_code=303)
    project = owned_project(db, pid, request)
    if not project:
        return RedirectResponse("/?notice=not_found", status_code=303)
    gate = service_gate(request, db, "svc_codes")
    if gate:
        return gate
    if db.query(CrawlRun).filter_by(project_id=pid, status="running").first():
        return RedirectResponse(f"/projects/{pid}/codes?notice=crawl_running",
                                status_code=303)
    if db.query(CodeCheckRun).filter_by(project_id=pid, status="running").first():
        return RedirectResponse(f"/projects/{pid}/codes?notice=already_running",
                                status_code=303)
    last = (db.query(CodeCheckRun).filter_by(project_id=pid)
            .order_by(CodeCheckRun.id.desc()).first())
    if last and last.started_at and last.status == "done":
        age = dt.datetime.utcnow() - last.started_at
        if age < dt.timedelta(hours=1):
            return RedirectResponse(f"/projects/{pid}/codes?notice=too_soon",
                                    status_code=303)

    run = CodeCheckRun(project_id=pid)
    db.add(run)
    db.commit()
    run_id = run.id

    def job():
        from app.core.codes.weekly import run_code_audit
        from app.core.heartbeat import run_heartbeat
        session = SessionLocal()
        try:
            row = session.get(CodeCheckRun, run_id)
            proj = session.get(type(project), pid)
            if row is None or proj is None:
                return
            with run_heartbeat(row.id):
                run_code_audit(session, proj, row)
        except Exception as e:
            from app.core.errors import safe_error
            safe_error(e, "manual code audit")
            session.rollback()
            row = session.get(CodeCheckRun, run_id)
            if row is not None and row.status == "running":
                row.status = "failed"
                row.error = "audit_error"
                row.finished_at = dt.datetime.utcnow()
                session.commit()
        finally:
            session.close()

    threading.Thread(target=job, daemon=True).start()
    return RedirectResponse(f"/projects/{pid}/codes", status_code=303)

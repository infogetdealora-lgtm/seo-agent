"""Report email: preview the exact message, then send it to the owner.

Preview and send are separate routes on purpose: the owner sees the subject and
the body before anything leaves the app, and the live check of this feature can
read the preview without mailing anyone (Ahmed, 2026-12-08).
"""
from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.core import notify
from app.db.models import CrawlRun, Issue
from app.db.session import get_db

from . import auth
from .routes import ctx, owned_project, require_user

router = APIRouter()


def _counts(db: Session, pid: int) -> tuple:
    run = (db.query(CrawlRun).filter_by(project_id=pid)
           .order_by(CrawlRun.id.desc()).first())
    if run is None:
        return {}, ""
    rows = (db.query(Issue.severity, func.count(Issue.id))
            .filter(Issue.crawl_run_id == run.id).group_by(Issue.severity).all())
    label = run.started_at.strftime("%Y-%m-%d %H:%M") if run.started_at else ""
    return {sev: int(n) for sev, n in rows}, label


def _base_url(request: Request) -> str:
    return str(request.base_url).rstrip("/")


@router.get("/projects/{pid}/report/email", response_class=HTMLResponse)
def report_email_preview(request: Request, pid: int, db: Session = Depends(get_db)):
    redir = require_user(request)
    if redir:
        return redir
    from app.main import templates
    project = owned_project(db, pid, request)
    if not project:
        return RedirectResponse("/?notice=not_found", status_code=303)
    counts, label = _counts(db, pid)
    msg = notify.report_email(project, counts, scan_label=label,
                              base_url=_base_url(request))
    user = auth.current_user_obj(request, db)
    return templates.TemplateResponse(request, "report_email.html", ctx(
        request, db, project=project, msg=msg, counts=counts, scan_label=label,
        to=(getattr(user, "email", "") or ""),
        notice=request.query_params.get("notice", ""),
        page_title="Report email · Zuhoor"))


@router.post("/projects/{pid}/report/email")
def report_email_send(request: Request, pid: int, db: Session = Depends(get_db)):
    redir = require_user(request)
    if redir:
        return redir
    project = owned_project(db, pid, request)
    if not project:
        return RedirectResponse("/?notice=not_found", status_code=303)
    user = auth.current_user_obj(request, db)
    to = (getattr(user, "email", "") or "").strip()
    if not to:
        return RedirectResponse(f"/projects/{pid}/report/email?notice=no_address",
                                status_code=303)
    counts, label = _counts(db, pid)
    result = notify.send_report(to, project, counts, scan_label=label,
                                base_url=_base_url(request))
    notice = "sent" if result["sent"] else "not_sent"
    return RedirectResponse(f"/projects/{pid}/report/email?notice={notice}",
                            status_code=303)

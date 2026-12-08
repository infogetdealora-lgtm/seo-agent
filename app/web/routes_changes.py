"""Change review page (Phase 3 UI): see every proposed fix, approve it, apply it,
verify it landed, or roll it back.

Nothing is written to a client site from here unless the row was approved first;
the engine enforces that, not the template.
"""
import csv
import io
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, File, Form, Request, UploadFile
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from sqlalchemy.orm import Session

from app import i18n
from app.core.changes import altfix, engine
from app.core.changes.fields import FLAG_KEY, is_advanced
from app.core.projsettings import get_flag, set_flag
from app.core.connectors.factory import connector_for
from app.db.models import Change, CrawlRun, Opportunity, Task
from app.db.session import get_db

from . import auth
from .routes import ctx, lang_of, owned_project, require_user

router = APIRouter()

STATUS_KEY = {
    "proposed": "changes.status.proposed",
    "approved": "changes.status.approved",
    "applied": "changes.status.applied",
    "verified": "changes.status.verified",
    "rolled_back": "changes.status.rolled_back",
    "rejected": "changes.status.rejected",
}


def _rows(db: Session, pid: int):
    return (db.query(Change).filter_by(project_id=pid)
            .order_by(Change.id.desc()).all())


_SOURCES = ("caption", "title", "link", "near", "none", "tracker")


def _alt_report(request: Request):
    """The counts the alt proposer just measured, read back off the redirect.

    The notice is a redirect, so the numbers ride on it as query params and the
    page prints them under the notice: how many alts were written, how many
    images were left alone, and where each suggestion came from (د. أحمد asked
    for the source mix, 8 December).
    """
    q = request.query_params
    if "w" not in q:
        return None
    lang = lang_of(request)
    parts = []
    for chunk in (q.get("s") or "").split(","):
        key, _, val = chunk.partition(":")
        if not key:
            continue
        label = i18n.t("changes.alt.src." + key, lang) if key in _SOURCES else key
        parts.append(f"{label} {val}")
    return {"written": q.get("w", "0"), "left": q.get("l", "0"),
            "pruned": q.get("p", "0"),
            "sources": " · ".join(parts) or "—"}


@router.get("/projects/{pid}/changes", response_class=HTMLResponse)
def changes_page(request: Request, pid: int, db: Session = Depends(get_db)):
    redir = require_user(request)
    if redir:
        return redir
    project = owned_project(db, pid, request)
    if not project:
        return RedirectResponse("/?notice=not_found", status_code=303)
    from app.main import templates

    rows = _rows(db, pid)
    lang = lang_of(request)
    # ?task=<id> comes from the dashboard task list: open the form already
    # filled from the task's own opportunity, and mark any change that matches.
    tid = request.query_params.get("task", "")
    task = None
    task_title = ""
    task_prefill = {}
    task_change_ids = set()
    if tid.isdigit():
        task = db.query(Task).filter_by(id=int(tid), project_id=pid).first()
        if task:
            task_title = ((task.title_ar if lang == "ar" else task.title_en)
                          or task.title_ar or task.title_en or "")
            meta = task.linked_changes or {}
            opp = None
            if meta.get("opportunity_id"):
                opp = (db.query(Opportunity)
                       .filter_by(id=meta["opportunity_id"], project_id=pid).first())
            if opp:
                task_prefill = {
                    "entity_type": "page",
                    "entity_id": opp.target,
                    "field": "title" if opp.type in ("low_ctr", "dropped") else "content",
                    "reason": i18n.t("opps.why." + opp.type, lang),
                }
                task_change_ids = {c.id for c in rows
                                   if c.entity_type == "page" and c.entity_id == opp.target}
    advanced_on = get_flag(db, pid, FLAG_KEY)
    conn = connector_for(db, project)
    can_write = getattr(conn, "writable", True)
    counts = {}
    for r in rows:
        counts[r.status] = counts.get(r.status, 0) + 1
    return templates.TemplateResponse(request, "changes.html", ctx(
        request, db, project=project, rows=rows, counts=counts,
        status_key=STATUS_KEY, can_write=can_write, advanced_on=advanced_on,
        is_advanced=is_advanced,
        task=task, task_title=task_title, task_prefill=task_prefill,
        task_change_ids=task_change_ids,
        notice=request.query_params.get("notice", ""),
        imported=_import_summary(request),
        alt_report=_alt_report(request),
        page_title=i18n.t("changes.title", lang)))


def _import_summary(request: Request):
    """What the last CSV import did, when the page was reached from one."""
    q = request.query_params
    if q.get("imported") != "1":
        return None
    out = {}
    for key in ("created", "updated", "unchanged", "invalid"):
        value = q.get(key, "")
        out[key] = int(value) if value.isdigit() else 0
    return out


def _one(db: Session, pid: int, cid: int):
    return db.query(Change).filter_by(id=cid, project_id=pid).first()


@router.post("/projects/{pid}/changes/{cid}/approve")
def change_approve(request: Request, pid: int, cid: int, db: Session = Depends(get_db)):
    redir = require_user(request)
    if redir:
        return redir
    project = owned_project(db, pid, request)
    row = _one(db, pid, cid)
    if not project or not row:
        return RedirectResponse("/?notice=not_found", status_code=303)
    if is_advanced(row.field) and not get_flag(db, pid, FLAG_KEY):
        return RedirectResponse(
            f"/projects/{pid}/changes?notice=advanced_locked", status_code=303)
    try:
        engine.approve(db, row, auth.current_user(request) or "")
    except engine.ChangeError:
        return RedirectResponse(f"/projects/{pid}/changes?notice=approve_failed", status_code=303)
    return RedirectResponse(f"/projects/{pid}/changes?notice=approved", status_code=303)


@router.post("/projects/{pid}/changes/{cid}/reject")
def change_reject(request: Request, pid: int, cid: int, db: Session = Depends(get_db)):
    redir = require_user(request)
    if redir:
        return redir
    project = owned_project(db, pid, request)
    row = _one(db, pid, cid)
    if not project or not row:
        return RedirectResponse("/?notice=not_found", status_code=303)
    try:
        engine.reject(db, row)
    except engine.ChangeError:
        return RedirectResponse(f"/projects/{pid}/changes?notice=reject_failed", status_code=303)
    return RedirectResponse(f"/projects/{pid}/changes?notice=rejected", status_code=303)


@router.post("/projects/{pid}/changes/{cid}/apply")
def change_apply(request: Request, pid: int, cid: int, db: Session = Depends(get_db)):
    redir = require_user(request)
    if redir:
        return redir
    project = owned_project(db, pid, request)
    row = _one(db, pid, cid)
    if not project or not row:
        return RedirectResponse("/?notice=not_found", status_code=303)
    try:
        engine.apply(db, row, connector_for(db, project))
    except engine.ChangeError:
        return RedirectResponse(f"/projects/{pid}/changes?notice=apply_failed", status_code=303)
    return RedirectResponse(f"/projects/{pid}/changes?notice=applied", status_code=303)


@router.post("/projects/{pid}/changes/{cid}/verify")
def change_verify(request: Request, pid: int, cid: int, db: Session = Depends(get_db)):
    redir = require_user(request)
    if redir:
        return redir
    project = owned_project(db, pid, request)
    row = _one(db, pid, cid)
    if not project or not row:
        return RedirectResponse("/?notice=not_found", status_code=303)
    try:
        ok = engine.verify(db, row, connector_for(db, project))
    except engine.ChangeError:
        return RedirectResponse(f"/projects/{pid}/changes?notice=verify_failed", status_code=303)
    notice = "verified" if ok else "verify_mismatch"
    return RedirectResponse(f"/projects/{pid}/changes?notice={notice}", status_code=303)


@router.post("/projects/{pid}/changes/{cid}/rollback")
def change_rollback(request: Request, pid: int, cid: int, db: Session = Depends(get_db)):
    redir = require_user(request)
    if redir:
        return redir
    project = owned_project(db, pid, request)
    row = _one(db, pid, cid)
    if not project or not row:
        return RedirectResponse("/?notice=not_found", status_code=303)
    try:
        engine.rollback(db, row, connector_for(db, project))
    except engine.ChangeError:
        return RedirectResponse(f"/projects/{pid}/changes?notice=rollback_failed", status_code=303)
    return RedirectResponse(f"/projects/{pid}/changes?notice=rolled_back", status_code=303)


@router.post("/projects/{pid}/changes/propose")
def change_propose(request: Request, pid: int,
                   entity_type: str = Form("post"), entity_id: str = Form(...),
                   field: str = Form(...), before: str = Form(""),
                   after: str = Form(...), reason_ar: str = Form(""),
                   db: Session = Depends(get_db)):
    """Record a proposal the owner wrote (prefilled from an opportunity)."""
    redir = require_user(request)
    if redir:
        return redir
    project = owned_project(db, pid, request)
    if not project:
        return RedirectResponse("/?notice=not_found", status_code=303)
    if is_advanced(field) and not get_flag(db, pid, FLAG_KEY):
        return RedirectResponse(
            f"/projects/{pid}/changes?notice=advanced_locked", status_code=303)
    row = engine.propose(db, pid, (entity_type or "post").strip(),
                         entity_id.strip(), field.strip(), before, after,
                         reason_ar.strip())
    notice = "proposed" if row else "nothing_to_change"
    return RedirectResponse(f"/projects/{pid}/changes?notice={notice}",
                            status_code=303)


@router.post("/projects/{pid}/changes/advanced")
def advanced_fields_toggle(request: Request, pid: int, db: Session = Depends(get_db)):
    """Unlock (or re-lock) slug/content for this project.

    The owner has to read the warning and press this on purpose; nothing else
    turns these two fields on, and approving an advanced change is refused
    while they are locked.
    """
    redir = require_user(request)
    if redir:
        return redir
    project = owned_project(db, pid, request)
    if not project:
        return RedirectResponse("/?notice=not_found", status_code=303)
    turn_on = not get_flag(db, pid, FLAG_KEY)
    set_flag(db, pid, FLAG_KEY, turn_on)
    notice = "advanced_on" if turn_on else "advanced_off"
    return RedirectResponse(f"/projects/{pid}/changes?notice={notice}",
                            status_code=303)


@router.post("/projects/{pid}/changes/propose-alt")
def propose_alt(request: Request, pid: int, db: Session = Depends(get_db)):
    """Turn the newest crawl's images-without-alt into proposed alt changes."""
    redir = require_user(request)
    if redir:
        return redir
    project = owned_project(db, pid, request)
    if not project:
        return RedirectResponse("/?notice=not_found", status_code=303)
    run = (db.query(CrawlRun).filter_by(project_id=pid, status="done")
           .order_by(CrawlRun.id.desc()).first())
    if not run:
        return RedirectResponse(f"/projects/{pid}/changes?notice=no_crawl", status_code=303)
    report = {}
    made = altfix.propose_for_run(db, project, run.id, report)
    notice = "alt_proposed" if made else "alt_none"
    sources = ",".join(f"{k}:{v}" for k, v in sorted(report.get("by_source", {}).items()))
    qs = urlencode({"notice": notice, "w": report.get("written", 0),
                    "l": report.get("left", 0),
                    "p": report.get("pruned", 0), "s": sources})
    return RedirectResponse(f"/projects/{pid}/changes?{qs}", status_code=303)


@router.get("/projects/{pid}/changes.csv")
def changes_csv(request: Request, pid: int, db: Session = Depends(get_db)):
    redir = require_user(request)
    if redir:
        return redir
    if not owned_project(db, pid, request):
        return RedirectResponse("/?notice=not_found", status_code=303)
    body = engine.export_csv(db, pid)
    return Response(body, media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition":
                             f'attachment; filename="changes-{pid}.csv"'})


@router.post("/projects/{pid}/changes/import")
async def changes_import(request: Request, pid: int,
                         file: UploadFile = File(None), text: str = Form(""),
                         db: Session = Depends(get_db)):
    """Import a CSV of edits as proposals. Never approves, never applies."""
    redir = require_user(request)
    if redir:
        return redir
    project = owned_project(db, pid, request)
    if not project:
        return RedirectResponse("/?notice=not_found", status_code=303)
    body = text or ""
    if file is not None:
        raw = await file.read()
        body = raw.decode("utf-8-sig", errors="replace")
    summary = engine.import_csv(db, pid, body)
    query = urlencode({"imported": "1", "created": summary["created"],
                       "updated": summary["updated"],
                       "unchanged": summary["unchanged"],
                       "invalid": summary["invalid"]})
    return RedirectResponse(f"/projects/{pid}/changes?{query}", status_code=303)

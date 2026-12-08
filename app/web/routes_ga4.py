"""GA4 reports page: the numbers behind the connection.

The connections screen stopped at "ready" because nothing read the grant.
This page reads it: sessions, users, page views and the top pages for the last
28 days, plus the property picker for an account that holds more than one
(Ahmed, 2026-12-08).
"""
from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy.orm import Session

from app.core.ga4 import google as ga4_google
from app.core.ga4 import reports as ga4_reports
from app.db.models import Connection
from app.db.session import get_db

from app import i18n
from .routes import ctx, lang_of, owned_project, require_user

router = APIRouter()

# One window for both reads, so the totals and the page list agree.
DAYS = 28


def _conn(db: Session, pid: int):
    return (db.query(Connection).filter_by(project_id=pid, type="ga4")
            .order_by(Connection.id.desc()).first())


@router.get("/projects/{pid}/analytics", response_class=HTMLResponse)
def analytics_page(request: Request, pid: int, db: Session = Depends(get_db)):
    redir = require_user(request)
    if redir:
        return redir
    from app.main import templates
    project = owned_project(db, pid, request)
    if not project:
        return RedirectResponse("/?notice=not_found", status_code=303)

    state = {"connected": False, "email": "", "property": "", "properties": [],
             "overview": None, "pages": [], "error": "", "days": DAYS}
    conn = _conn(db, pid)
    if conn is not None and conn.encrypted_credentials:
        state["connected"] = True
        creds = ga4_google.read_creds(conn.encrypted_credentials)
        state["email"] = creds.get("email", "")
        state["property"] = creds.get("property", "")
        try:
            if state["property"]:
                state["overview"] = ga4_reports.overview(creds, state["property"], DAYS)
                state["pages"] = ga4_reports.top_pages(creds, state["property"], DAYS, 10)
            else:
                state["properties"] = ga4_reports.list_properties(creds)
        except ga4_reports.Ga4Error as exc:
            state["error"] = exc.code
    return templates.TemplateResponse(request, "analytics_ga4.html", ctx(
        request, db, project=project, page_title=i18n.t("analytics.title", lang_of(request)),
        **state))


@router.post("/projects/{pid}/analytics/property")
def analytics_pick_property(request: Request, pid: int, property: str = Form(""),
                            db: Session = Depends(get_db)):
    redir = require_user(request)
    if redir:
        return redir
    project = owned_project(db, pid, request)
    if not project:
        return RedirectResponse("/?notice=not_found", status_code=303)
    conn = _conn(db, pid)
    if conn is None or not conn.encrypted_credentials:
        return RedirectResponse(f"/projects/{pid}/connections", status_code=303)
    prop = (property or "").strip()
    if not prop.startswith("properties/") or not prop.split("/")[-1].isdigit():
        return RedirectResponse(f"/projects/{pid}/analytics?notice=bad_property",
                                status_code=303)
    creds = ga4_google.read_creds(conn.encrypted_credentials)
    conn.encrypted_credentials = ga4_reports.with_property(creds, prop)
    db.add(conn)
    db.commit()
    return RedirectResponse(f"/projects/{pid}/analytics?notice=property_saved",
                            status_code=303)

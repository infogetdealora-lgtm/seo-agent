"""Tracking page: which measurement tags this site really carries.

Search Console is already connected elsewhere; this page adds GA4 and the
TikTok pixel — the owner pastes the identifier, the app checks the live page
and says whether the tag is there (Ahmed, 2026-12-04).
"""
from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy.orm import Session

from app.core import tracking
from app.core.projsettings import get_value
from app.core.gsc.conn import newest_gsc
from app.db.models import Connection
from app.db.session import get_db

from app import i18n
from .routes import ctx, lang_of, owned_project, require_user

router = APIRouter()


def _gsc(db: Session, pid: int):
    # One reader for the project's Search Console connection, so this page and
    # the connections page can never disagree (Ahmed, 10 Dec).
    return newest_gsc(db, pid)


@router.get("/projects/{pid}/tracking", response_class=HTMLResponse)
def tracking_page(request: Request, pid: int, db: Session = Depends(get_db)):
    redir = require_user(request)
    if redir:
        return redir
    from app.main import templates
    project = owned_project(db, pid, request)
    if not project:
        return RedirectResponse("/?notice=not_found", status_code=303)
    state = tracking.load(db, pid)
    return templates.TemplateResponse(request, "tracking.html", ctx(
        request, db, project=project, gsc=_gsc(db, pid),
        ga4=state["ga4"], tiktok=state["tiktok"], extra=state["extra"],
        last=state["last"],
        notice=request.query_params.get("notice", ""),
        page_title=i18n.t("tracking.title", lang_of(request))))


@router.post("/projects/{pid}/tracking")
def tracking_save(request: Request, pid: int, ga4_id: str = Form(""),
                  tiktok_id: str = Form(""), meta_id: str = Form(""),
                  snap_id: str = Form(""), x_id: str = Form(""), db: Session = Depends(get_db)):
    redir = require_user(request)
    if redir:
        return redir
    project = owned_project(db, pid, request)
    if not project:
        return RedirectResponse("/?notice=not_found", status_code=303)
    ga4 = tracking.normalize_ga4(ga4_id)
    tiktok = tracking.normalize_tiktok(tiktok_id)
    if ga4_id.strip() and not ga4:
        return RedirectResponse(f"/projects/{pid}/tracking?notice=bad_ga4",
                                status_code=303)
    if tiktok_id.strip() and not tiktok:
        return RedirectResponse(f"/projects/{pid}/tracking?notice=bad_tiktok",
                                status_code=303)
    raw = {"meta": meta_id, "snap": snap_id, "x": x_id}
    extra = {n: tracking.NORMALIZERS[n](v) for n, v in raw.items()}
    for n, v in raw.items():
        if v.strip() and not extra[n]:
            return RedirectResponse(f"/projects/{pid}/tracking?notice=bad_{n}",
                                    status_code=303)
    try:
        kw = {"extra_ids": extra} if any(extra.values()) else {}
        result = tracking.check_site(project.base_url, ga4, tiktok, **kw)
    except Exception as exc:                      # a check never blocks the save
        result = {"checked": False, "error": type(exc).__name__}
    tracking.save(db, pid, ga4, tiktok, result, extra)
    return RedirectResponse(f"/projects/{pid}/tracking?notice=checked",
                            status_code=303)

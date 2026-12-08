"""The page inspector: one URL measured, on screen and as JSON (ج-16).

Twelve facts about a single page - the same ones the audit checks use - so a
person can look at any URL in the project (or a rival's) without waiting for a
whole crawl. The screen and the API read the same function, so they can never
disagree.
"""
from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from sqlalchemy.orm import Session

from app import i18n
from app.core.seo.inspect import inspect
from app.db.session import get_db

from .routes import ctx, lang_of, owned_project, require_user
from .routes_gsc import _zx_nav

router = APIRouter()


@router.get("/projects/{pid}/inspector", response_class=HTMLResponse)
def inspector_page(request: Request, pid: int, url: str = "", keyword: str = "",
                   db: Session = Depends(get_db)):
    redir = require_user(request)
    if redir:
        return redir
    from app.main import templates
    project = owned_project(db, pid, request)
    if not project:
        return RedirectResponse("/", status_code=303)
    result = inspect(url, keyword) if url.strip() else None
    nav, nav_tabs = _zx_nav(pid)
    return templates.TemplateResponse(
        request, "inspector_zx.html",
        ctx(request, db, project=project, url=url, keyword=keyword, result=result,
            nav=nav, nav_tabs=nav_tabs, nav_current="inspector",
            page_title=i18n.t("zx.insp.title", lang_of(request))))


@router.get("/projects/{pid}/inspector.json")
def inspector_json(request: Request, pid: int, url: str = "", keyword: str = "",
                   db: Session = Depends(get_db)):
    if require_user(request):
        return JSONResponse({"error": "login"}, status_code=401)
    if not owned_project(db, pid, request):
        return JSONResponse({"error": "not_found"}, status_code=404)
    if not url.strip():
        return JSONResponse({"error": "no_url"}, status_code=400)
    return JSONResponse(inspect(url, keyword))

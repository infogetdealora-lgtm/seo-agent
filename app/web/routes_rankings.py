"""Daily keyword rank page (T8), read from stored Search Console data."""
from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from sqlalchemy.orm import Session

from app import i18n
from app.core import rank_tracker
from app.db.session import get_db

from .routes import ctx, lang_of, owned_project, require_user

router = APIRouter()


@router.get("/projects/{pid}/rankings", response_class=HTMLResponse)
def rankings_page(request: Request, pid: int, db: Session = Depends(get_db)):
    redir = require_user(request)
    if redir:
        return redir
    from app.main import templates
    project = owned_project(db, pid, request)
    if not project:
        return RedirectResponse("/?notice=not_found", status_code=303)
    rows = rank_tracker.daily_ranks(db, pid)
    return templates.TemplateResponse(request, "rankings.html", ctx(
        request, db, project=project, rows=rows,
        page_title=i18n.t("rankings.title", lang_of(request))))


@router.get("/projects/{pid}/rankings.json")
def rankings_json(request: Request, pid: int, db: Session = Depends(get_db)):
    if require_user(request):
        return JSONResponse({"error": "login"}, status_code=401)
    if not owned_project(db, pid, request):
        return JSONResponse({"error": "not_found"}, status_code=404)
    rows = rank_tracker.daily_ranks(db, pid)
    for r in rows:
        r["series"] = [[d.isoformat(), p] for d, p in r["series"]]
    return {"project_id": pid, "rows": rows}

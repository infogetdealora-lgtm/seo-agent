"""Phase 2: client intake screen + live client profile with a timeline."""
from fastapi import APIRouter, Request, Depends, Form
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy.orm import Session
from app.db.session import get_db
from app.db.models import ClientProfile, ClientEvent, utcnow
from app.core import client_profile as cp
from app.core.countries import COUNTRIES
from app import i18n
from .routes import ctx, require_user, owned_project, lang_of

router = APIRouter()


def _completeness(p) -> int:
    if not p:
        return 0
    parts = [bool(p.markets), bool(p.industry), bool(p.competitors),
             bool(p.channels), bool(p.goals)]
    return round(100 * sum(parts) / len(parts))


@router.get("/projects/{pid}/client", response_class=HTMLResponse)
def client_page(request: Request, pid: int, db: Session = Depends(get_db)):
    redir = require_user(request)
    if redir:
        return redir
    project = owned_project(db, pid, request)
    if not project:
        return RedirectResponse("/?notice=not_found", status_code=303)
    from app.main import templates
    prof = db.query(ClientProfile).filter_by(project_id=pid).first()
    return templates.TemplateResponse(request, "client.html", ctx(
        request, db, project=project, prof=prof, pct=_completeness(prof),
        events=cp.timeline(db, project), countries=COUNTRIES,
        channels=cp.CHANNELS, industries=cp.INDUSTRIES,
        bad=(lambda v: int(v) if v.isdigit() and int(v) < 1000 else None)(request.query_params.get("bad", "")),
        saved=request.query_params.get("saved"),
        page_title=i18n.t("client.title", lang_of(request))))


@router.post("/projects/{pid}/client")
def save_client(request: Request, pid: int, db: Session = Depends(get_db),
                markets: list[str] = Form(default=[]), industry: str = Form(""),
                competitors: str = Form(""), channels: list[str] = Form(default=[]),
                goals: str = Form("")):
    redir = require_user(request)
    if redir:
        return redir
    project = owned_project(db, pid, request)  # per-account isolation
    if not project:
        return RedirectResponse("/?notice=not_found", status_code=303)
    data, bad = cp.clean_profile(markets, industry, competitors, channels, goals,
                                 own_domain=project.base_url)
    prof = db.query(ClientProfile).filter_by(project_id=pid).first()
    if not prof:
        prof = ClientProfile(project_id=pid)
        db.add(prof)
    for k, v in data.items():
        setattr(prof, k, v)
    prof.updated_at = utcnow()
    db.add(ClientEvent(project_id=pid, kind="profile_saved",
                       detail=f"{_completeness(prof)}%"))
    db.commit()
    q = "saved=1" + ("&bad=%d" % len(bad) if bad else "")
    return RedirectResponse(f"/projects/{pid}/client?{q}", status_code=303)

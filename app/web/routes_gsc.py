"""Phase 2 web routes: Google connect flow, sync, weekly tasks, dashboard."""
import threading
from fastapi import APIRouter, Request, Depends, Form
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy.orm import Session
from itsdangerous import URLSafeSerializer, BadSignature
from app.db.session import get_db, SessionLocal
from app.db.models import Project, Connection, Task
from app.config import get_settings
from app.core.gsc import google as g
from app.core.gsc.sync import sync_project
from app.core.opportunities.finders import collect as collect_opportunities
from app.core.planner.weekly import generate_weekly_tasks, iso_week
from app.core.planner.dashboard import health_score, daily_series
from . import auth
from .routes import ctx, require_user

router = APIRouter()


def _state_signer():
    return URLSafeSerializer(get_settings().secret_key, salt="gsc-oauth")


def _redirect_uri(request: Request) -> str:
    return str(request.base_url).rstrip("/") + "/oauth/google/callback"


def _gsc_connection(db: Session, pid: int):
    return (db.query(Connection)
            .filter_by(project_id=pid, type="gsc")
            .order_by(Connection.id.desc()).first())


@router.get("/projects/{pid}/connect/google")
def connect_google(request: Request, pid: int, db: Session = Depends(get_db)):
    redir = require_user(request)
    if redir:
        return redir
    if not g.configured():
        return HTMLResponse("Google OAuth is not configured (GOOGLE_CLIENT_ID/SECRET).",
                            status_code=500)
    if not db.get(Project, pid):
        return RedirectResponse("/", status_code=303)
    state = _state_signer().dumps({"pid": pid})
    return RedirectResponse(g.auth_url(_redirect_uri(request), state), status_code=303)


@router.get("/oauth/google/callback")
def google_callback(request: Request, code: str = "", state: str = "",
                    error: str = "", db: Session = Depends(get_db)):
    redir = require_user(request)
    if redir:
        return redir
    if error or not code:
        return RedirectResponse("/?gsc=denied", status_code=303)
    try:
        pid = _state_signer().loads(state)["pid"]
    except BadSignature:
        return RedirectResponse("/?gsc=badstate", status_code=303)
    tokens = g.exchange_code(code, _redirect_uri(request))
    sites = g.list_sites(tokens["access_token"])
    if not sites:
        return RedirectResponse(f"/projects/{pid}?gsc=nosites", status_code=303)
    if len(sites) == 1:
        return _save_connection(db, pid, tokens, sites[0])
    # several properties: let the user pick (token kept in a short-lived signed cookie)
    resp = RedirectResponse(f"/projects/{pid}/connect/google/property", status_code=303)
    resp.set_cookie("gsc_pending",
                    URLSafeSerializer(get_settings().secret_key, salt="gsc-pending")
                    .dumps({"pid": pid, "tokens": tokens, "sites": sites}),
                    httponly=True, samesite="lax", max_age=600)
    return resp


@router.get("/projects/{pid}/connect/google/property", response_class=HTMLResponse)
def pick_property(request: Request, pid: int, db: Session = Depends(get_db)):
    redir = require_user(request)
    if redir:
        return redir
    from app.main import templates
    pending = _read_pending(request)
    if not pending or pending["pid"] != pid:
        return RedirectResponse(f"/projects/{pid}", status_code=303)
    return templates.TemplateResponse(request, "connect_property.html",
                                      ctx(request, project=db.get(Project, pid),
                                          sites=pending["sites"]))


@router.post("/projects/{pid}/connect/google/property")
def save_property(request: Request, pid: int, site: str = Form(...),
                  db: Session = Depends(get_db)):
    if not auth.current_user(request):
        return RedirectResponse("/login", status_code=303)
    pending = _read_pending(request)
    if not pending or pending["pid"] != pid or site not in pending["sites"]:
        return RedirectResponse(f"/projects/{pid}", status_code=303)
    resp = _save_connection(db, pid, pending["tokens"], site)
    resp.delete_cookie("gsc_pending")
    return resp


def _read_pending(request: Request):
    raw = request.cookies.get("gsc_pending")
    if not raw:
        return None
    try:
        return URLSafeSerializer(get_settings().secret_key, salt="gsc-pending").loads(raw)
    except BadSignature:
        return None


def _save_connection(db: Session, pid: int, tokens: dict, site: str):
    conn = _gsc_connection(db, pid) or Connection(project_id=pid, type="gsc")
    conn.encrypted_credentials = g.creds_to_encrypted(tokens, site)
    conn.scopes = tokens.get("scope", g.SCOPE)
    conn.status = "active"
    db.add(conn)
    db.commit()
    return RedirectResponse(f"/projects/{pid}?gsc=connected", status_code=303)


@router.post("/projects/{pid}/gsc/sync")
def sync_now(request: Request, pid: int, db: Session = Depends(get_db)):
    if not auth.current_user(request):
        return RedirectResponse("/login", status_code=303)
    if not db.get(Project, pid):
        return RedirectResponse("/", status_code=303)

    def job():
        session = SessionLocal()
        try:
            project = session.get(Project, pid)
            conn = _gsc_connection(session, pid)
            if conn and conn.status == "active":
                sync_project(session, project, conn)
                collect_opportunities(session, pid)
                generate_weekly_tasks(session, pid)
        finally:
            session.close()

    threading.Thread(target=job, daemon=True).start()
    return RedirectResponse(f"/projects/{pid}/dashboard", status_code=303)


@router.get("/projects/{pid}/dashboard", response_class=HTMLResponse)
def dashboard(request: Request, pid: int, db: Session = Depends(get_db)):
    redir = require_user(request)
    if redir:
        return redir
    from app.main import templates
    project = db.get(Project, pid)
    if not project:
        return RedirectResponse("/", status_code=303)
    conn = _gsc_connection(db, pid)
    tasks = (db.query(Task).filter_by(project_id=pid, week=iso_week())
             .order_by(Task.impact.desc(), Task.effort).all())
    return templates.TemplateResponse(
        request, "dashboard.html",
        ctx(request, project=project, connection=conn, tasks=tasks,
            health=health_score(db, pid), series=daily_series(db, pid)))


@router.post("/projects/{pid}/tasks/{tid}/done")
def task_done(request: Request, pid: int, tid: int, db: Session = Depends(get_db)):
    if not auth.current_user(request):
        return RedirectResponse("/login", status_code=303)
    task = db.get(Task, tid)
    if task and task.project_id == pid:
        task.status = "done"
        db.commit()
    return RedirectResponse(f"/projects/{pid}/dashboard", status_code=303)

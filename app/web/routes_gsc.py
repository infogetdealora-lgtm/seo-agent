"""Phase 2 web routes: Google connect flow, sync, weekly tasks, dashboard."""
import json
import threading
from fastapi import APIRouter, Request, Depends, Form, UploadFile, File
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy.orm import Session
from sqlalchemy import func
from itsdangerous import URLSafeSerializer, BadSignature
from app.db.session import get_db, SessionLocal
from app.db.models import Project, Connection, Task, CrawlRun, Issue
from app.config import get_settings
from app.core.gsc import google as g
from app.core.crypto import encrypt_secret
from app.core.gsc.sync import attempt_sync, sync_project
from app.core.opportunities.finders import collect as collect_opportunities
from app.core.planner.weekly import generate_weekly_tasks, iso_week
from app.core.planner.dashboard import health_score, daily_series
from . import auth
from app import i18n
from .routes import (ctx, require_user, owned_project, plan_limits,
                     is_free_user, lang_of)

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
    if not owned_project(db, pid, request):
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
    if not owned_project(db, pid, request):
        return RedirectResponse("/", status_code=303)
    tokens = g.exchange_code(code, _redirect_uri(request))
    tokens["email"] = g.account_email(tokens.get("access_token", ""))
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
    project = owned_project(db, pid, request)
    if not project:
        return RedirectResponse("/", status_code=303)
    return templates.TemplateResponse(request, "connect_property.html",
                                      ctx(request, db, project=project,
                                          sites=pending["sites"]))


@router.post("/projects/{pid}/connect/google/property")
def save_property(request: Request, pid: int, site: str = Form(...),
                  db: Session = Depends(get_db)):
    if not auth.current_user(request):
        return RedirectResponse("/login", status_code=303)
    pending = _read_pending(request)
    if not pending or pending["pid"] != pid or site not in pending["sites"]:
        return RedirectResponse(f"/projects/{pid}", status_code=303)
    if not owned_project(db, pid, request):
        return RedirectResponse("/", status_code=303)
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
    if not owned_project(db, pid, request):
        return RedirectResponse("/", status_code=303)

    def job():
        session = SessionLocal()
        try:
            project = session.get(Project, pid)
            conn = _gsc_connection(session, pid)
            if conn and conn.status == "active":
                attempt_sync(session, pid)
                try:
                    collect_opportunities(session, pid)
                    generate_weekly_tasks(session, pid)
                except Exception:  # noqa: BLE001 - sync result is already recorded
                    session.rollback()
        finally:
            session.close()

    threading.Thread(target=job, daemon=True).start()
    _dash_cache.pop(("health", pid), None)
    _dash_cache.pop(("series", pid), None)
    return RedirectResponse(f"/projects/{pid}/dashboard", status_code=303)


# Dashboard reads (health + 28-day series) aggregate over the whole GSC table,
# so they are the heaviest queries the dashboard makes. A short in-process TTL
# keeps repeated page loads from re-reading the same rows: egress on the free
# Neon plan is capped at 5 GB/month per project.
_DASH_TTL = 60.0
_dash_cache: dict = {}


def _cached(key, fn, ttl: float = _DASH_TTL):
    import time as _t
    now = _t.time()
    hit = _dash_cache.get(key)
    if hit and now - hit[0] < ttl:
        return hit[1]
    val = fn()
    _dash_cache[key] = (now, val)
    return val


def _technical_summary(db: Session, pid: int, lang: str):
    """Last finished crawl -> technical health score + top issue groups.

    Runs without any Google connection: the technical audit is the part of the
    product that works from the first crawl, so the dashboard must show it even
    when Search Console is not connected yet (Kareem round 5)."""
    from app.core.reports.report import health_score as tech_score, SEVERITY_ORDER
    from app.core.audit.base import REGISTRY
    run = (db.query(CrawlRun).filter_by(project_id=pid, status="done")
           .order_by(CrawlRun.id.desc()).first())
    if not run:
        return None
    rows = (db.query(Issue.check_id, Issue.severity, func.count(Issue.id))
            .filter(Issue.crawl_run_id == run.id)
            .group_by(Issue.check_id, Issue.severity).all())
    by_sev: dict[str, int] = {}
    groups: dict[tuple, int] = {}
    for check_id, sev, n in rows:
        by_sev[sev] = by_sev.get(sev, 0) + n
        groups[(check_id, sev)] = groups.get((check_id, sev), 0) + n
    order = lambda kv: (SEVERITY_ORDER.index(kv[0][1])
                        if kv[0][1] in SEVERITY_ORDER else 99, -kv[1])
    top = []
    for (check_id, sev), n in sorted(groups.items(), key=order)[:3]:
        check = REGISTRY.get(check_id)
        label = ((check.title_ar if lang == "ar" else check.title_en)
                 if check else check_id)
        top.append({"label": label, "severity": sev, "n": n})
    return {"score": tech_score(by_sev, run.pages_count or 0), "by_sev": by_sev, "top": top,
            "run_id": run.id, "pages": run.pages_count or 0}


@router.get("/projects/{pid}/dashboard", response_class=HTMLResponse)
def dashboard(request: Request, pid: int, db: Session = Depends(get_db)):
    redir = require_user(request)
    if redir:
        return redir
    from app.main import templates
    project = owned_project(db, pid, request)
    if not project:
        return RedirectResponse("/", status_code=303)
    conn = _gsc_connection(db, pid)
    from .routes import auth as _a
    user = _a.current_user_obj(request, db)
    limits = plan_limits(user)
    tasks = []
    if limits["tasks"]:
        tasks = (db.query(Task).filter_by(project_id=pid, week=iso_week())
                 .order_by(Task.impact.desc(), Task.effort).all())
    tech = _technical_summary(db, pid, lang_of(request))
    top_queries = []
    if not tasks:
        from sqlalchemy import func
        from app.db.models import GscQuery
        top_queries = (db.query(GscQuery.query,
                                func.sum(GscQuery.impressions).label("impressions"),
                                func.sum(GscQuery.clicks).label("clicks"),
                                func.avg(GscQuery.position).label("pos"))
                       .filter(GscQuery.project_id == pid)
                       .group_by(GscQuery.query)
                       .order_by(func.sum(GscQuery.impressions).desc())
                       .limit(limits["queries"] or 10).all())
    return templates.TemplateResponse(
        request, "dashboard.html",
        ctx(request, db, project=project, connection=conn, tasks=tasks,
            top_queries=top_queries, locked_tasks=not limits["tasks"], tech=tech,
            page_title=i18n.t("dash.title", lang_of(request)),
            health=_cached(("health", pid), lambda: health_score(db, pid)),
            series=_cached(("series", pid), lambda: daily_series(db, pid))))


OPP_TYPES = ("near_page_one", "low_ctr", "cannibalization", "dropped")


@router.get("/projects/{pid}/opportunities", response_class=HTMLResponse)
def opportunities_page(request: Request, pid: int, db: Session = Depends(get_db)):
    """Opportunity list: every detected opportunity with its evidence."""
    redir = require_user(request)
    if redir:
        return redir
    from app.main import templates
    from app.db.models import Opportunity
    from app.core.opportunities.finders import WINDOW_DAYS
    project = owned_project(db, pid, request)
    if not project:
        return RedirectResponse("/?notice=not_found", status_code=303)
    rows = (db.query(Opportunity).filter_by(project_id=pid, status="open")
            .order_by(Opportunity.score.desc()).all())
    groups = []
    for otype in OPP_TYPES:
        items = [o for o in rows if o.type == otype]
        if items:
            groups.append({"type": otype, "opps": items})
    return templates.TemplateResponse(request, "opportunities.html", ctx(
        request, db, project=project, groups=groups, total=len(rows),
        window_days=WINDOW_DAYS, connection=_gsc_connection(db, pid),
        notice=request.query_params.get("notice", ""),
        page_title=i18n.t("opps.title", lang_of(request))))


@router.post("/projects/{pid}/opportunities/refresh")
def opportunities_refresh(request: Request, pid: int,
                          db: Session = Depends(get_db)):
    """Re-run the finders and rebuild this week's plan from what they found."""
    redir = require_user(request)
    if redir:
        return redir
    project = owned_project(db, pid, request)
    if not project:
        return RedirectResponse("/?notice=not_found", status_code=303)
    collect_opportunities(db, pid)
    generate_weekly_tasks(db, pid)
    return RedirectResponse(f"/projects/{pid}/opportunities?notice=refreshed",
                            status_code=303)


@router.post("/projects/{pid}/tasks/{tid}/done")
def task_done(request: Request, pid: int, tid: int, db: Session = Depends(get_db)):
    if not auth.current_user(request):
        return RedirectResponse("/login", status_code=303)
    from .routes import auth as _a
    user = _a.current_user_obj(request, db)
    task = db.get(Task, tid)
    if (task and task.project_id == pid and owned_project(db, pid, request)
            and plan_limits(user)["tasks"]):
        task.status = "done"
        db.commit()
    return RedirectResponse(f"/projects/{pid}/dashboard", status_code=303)


# ---- Multi-service connections screen (Ahmed, 1 Dec 23:00) ----
from app.core.connectors.webmasters import test_bing_api_key, test_yandex_token
from app.core.crypto import encrypt_secret
import json as _json

SERVICES = [
    {"type": "gsc", "name": "Google Search Console", "kind": "oauth"},
    {"type": "bing", "name": "Bing Webmaster Tools", "kind": "api_key"},
    {"type": "yandex", "name": "Yandex Webmaster", "kind": "token"},
]


@router.get("/projects/{pid}/connections", response_class=HTMLResponse)
def connections_page(request: Request, pid: int, db: Session = Depends(get_db)):
    redir = require_user(request)
    if redir:
        return redir
    from app.main import templates
    project = owned_project(db, pid, request)
    if not project:
        return RedirectResponse("/", status_code=303)
    conns = {c.type: c for c in db.query(Connection).filter_by(project_id=pid).all()}
    cards = []
    for s in SERVICES:
        c = conns.get(s["type"])
        card = dict(s)
        card["connected"] = bool(c and c.status == "active")
        card["oauth_ready"] = g.configured() if s["kind"] == "oauth" else True
        if s["type"] == "gsc" and card["connected"]:
            card["sync_attempted_at"] = c.sync_attempted_at
            card["sync_rows"] = c.sync_rows or 0
            card["sync_error"] = c.sync_error
            # which Search Console property the sync reads: an empty dashboard
            # is usually a property/account mismatch, not a broken sync
            try:
                _creds = g.read_creds(c.encrypted_credentials)
                card["property"] = _creds.get("property") or ""
                card["account_email"] = _creds.get("email") or ""
            except Exception:  # noqa: BLE001 - never break the page over a token
                card["property"] = ""
                card["account_email"] = ""
        if s["type"] == "bing" and card["connected"]:
            from app.db.models import BingQuery
            last = db.query(func.max(BingQuery.week)).filter(BingQuery.project_id == pid).scalar()
            card["bing_week"] = last
            card["bing_rows"] = ([] if not last else
                                 db.query(BingQuery).filter_by(project_id=pid, week=last)
                                 .order_by(BingQuery.impressions.desc()).limit(20).all())
        cards.append(card)
    return templates.TemplateResponse(request, "connections.html",
                                      ctx(request, db, project=project, cards=cards,
                                          page_title=i18n.t("project.connections",
                                                            lang_of(request)),
                                          error=request.query_params.get("err")))


@router.get("/projects/{pid}/connections/gsc/properties", response_class=HTMLResponse)
def gsc_property_picker(request: Request, pid: int, db: Session = Depends(get_db)):
    """List the properties this connection's Google account can read.

    Lets the user switch the stored property without redoing the whole OAuth
    consent, and shows which properties the connected account actually owns -
    the usual reason a sync returns zero rows."""
    redir = require_user(request)
    if redir:
        return redir
    from app.main import templates
    project = owned_project(db, pid, request)
    if not project:
        return RedirectResponse("/", status_code=303)
    conn = _gsc_connection(db, pid)
    if not conn or conn.status != "active":
        return RedirectResponse(f"/projects/{pid}/connections", status_code=303)
    sites, error = [], None
    try:
        token = g.valid_access_token(conn)
        db.commit()  # the refresh may have rewritten the tokens
        sites = g.list_sites(token)
    except Exception as exc:  # noqa: BLE001 - the message is the whole point
        error = f"{type(exc).__name__}: {exc}"[:300]
    current = g.read_creds(conn.encrypted_credentials).get("property") or ""
    return templates.TemplateResponse(
        request, "connect_property.html",
        ctx(request, db, project=project, sites=sites, current=current, error=error,
            action=f"/projects/{pid}/connections/gsc/property",
            page_title=i18n.t("conn.gsc.property", lang_of(request))))


@router.post("/projects/{pid}/connections/gsc/property")
def save_gsc_property(request: Request, pid: int, site: str = Form(...),
                      db: Session = Depends(get_db)):
    if not auth.current_user(request):
        return RedirectResponse("/login", status_code=303)
    if not owned_project(db, pid, request):
        return RedirectResponse("/", status_code=303)
    conn = _gsc_connection(db, pid)
    if not conn or conn.status != "active":
        return RedirectResponse(f"/projects/{pid}/connections", status_code=303)
    back = f"/projects/{pid}/connections/gsc/properties"
    try:
        token = g.valid_access_token(conn)
        allowed = g.list_sites(token)
    except Exception:  # noqa: BLE001
        return RedirectResponse(back, status_code=303)
    # never trust the posted value: it must be a property Google itself lists
    if site not in allowed:
        return RedirectResponse(back, status_code=303)
    creds = g.read_creds(conn.encrypted_credentials)
    creds["property"] = site
    conn.encrypted_credentials = encrypt_secret(json.dumps(creds))
    conn.sync_attempted_at = None
    conn.sync_rows = None
    conn.sync_error = None
    db.commit()
    return RedirectResponse(f"/projects/{pid}/connections", status_code=303)


@router.post("/projects/{pid}/connections/gsc/disconnect")
def disconnect_gsc(request: Request, pid: int, db: Session = Depends(get_db)):
    if not auth.current_user(request):
        return RedirectResponse("/login", status_code=303)
    if not owned_project(db, pid, request):
        return RedirectResponse("/", status_code=303)
    conn = _gsc_connection(db, pid)
    if conn:
        conn.status = "disconnected"
        db.commit()
    return RedirectResponse(f"/projects/{pid}/connections?disconnected=1", status_code=303)


@router.post("/projects/{pid}/connections/{stype}")
def save_service_key(request: Request, pid: int, stype: str,
                     api_key: str = Form(""), token: str = Form(""),
                     db: Session = Depends(get_db)):
    if not auth.current_user(request):
        return RedirectResponse("/login", status_code=303)
    if not owned_project(db, pid, request) or stype not in ("bing", "yandex"):
        return RedirectResponse("/", status_code=303)
    if stype == "bing":
        ok, err = test_bing_api_key(api_key)
        payload = {"api_key": api_key}
    else:
        ok, err = test_yandex_token(token)
        payload = {"oauth_token": token}
    if not ok:
        return RedirectResponse(f"/projects/{pid}/connections?err={stype}", status_code=303)
    conn = (db.query(Connection).filter_by(project_id=pid, type=stype).first()
            or Connection(project_id=pid, type=stype))
    conn.encrypted_credentials = encrypt_secret(_json.dumps(payload))
    conn.status = "active"
    db.add(conn)
    db.commit()
    return RedirectResponse(f"/projects/{pid}/connections", status_code=303)


_BING_LAST_SYNC: dict[int, float] = {}
BING_SYNC_COOLDOWN = 600  # seconds


# ---- Bing Webmaster: sync + disconnect (per-account: owned_project only) ----
@router.post("/projects/{pid}/connections/bing/sync")
def bing_sync(request: Request, pid: int, db: Session = Depends(get_db)):
    if not auth.current_user(request):
        return RedirectResponse("/login", status_code=303)
    project = owned_project(db, pid, request)
    if not project:
        return RedirectResponse("/", status_code=303)
    from app.db.models import BingQuery
    from app.core.crypto import decrypt_secret
    from app.core.connectors import bing
    conn = db.query(Connection).filter_by(project_id=pid, type="bing", status="active").first()
    if not conn:
        return RedirectResponse(f"/projects/{pid}/connections", status_code=303)
    # rate limit: one Bing sync per project per 10 minutes (key quota + our DB)
    import time as _time
    now = _time.time()
    last = _BING_LAST_SYNC.get(pid, 0)
    if now - last < BING_SYNC_COOLDOWN:
        return RedirectResponse(f"/projects/{pid}/connections?err=bing_rate", status_code=303)
    _BING_LAST_SYNC[pid] = now
    try:
        key = _json.loads(decrypt_secret(conn.encrypted_credentials))["api_key"]
        site = bing.pick_site(project.base_url, bing.get_user_sites(key))
        if not site:
            return RedirectResponse(f"/projects/{pid}/connections?err=bing_site", status_code=303)
        rows = bing.fetch_query_stats(key, site)
    except Exception:
        return RedirectResponse(f"/projects/{pid}/connections?err=bing_sync", status_code=303)
    db.query(BingQuery).filter_by(project_id=pid).delete()
    db.add_all(BingQuery(project_id=pid, **r) for r in rows)
    db.commit()
    return RedirectResponse(f"/projects/{pid}/connections?synced=bing", status_code=303)


@router.post("/projects/{pid}/connections/{stype}/disconnect")
def disconnect_webmaster(request: Request, pid: int, stype: str, db: Session = Depends(get_db)):
    if not auth.current_user(request):
        return RedirectResponse("/login", status_code=303)
    if not owned_project(db, pid, request) or stype not in ("bing", "yandex"):
        return RedirectResponse("/", status_code=303)
    conn = db.query(Connection).filter_by(project_id=pid, type=stype).first()
    if conn:
        conn.status = "disconnected"
        conn.encrypted_credentials = None   # drop the stored key on disconnect
        if stype == "bing":
            from app.db.models import BingQuery
            db.query(BingQuery).filter_by(project_id=pid).delete()
        db.commit()
    return RedirectResponse(f"/projects/{pid}/connections", status_code=303)


# ---- Generative AI performance: manual export import (no API exists) ----
GENAI_MAX_BYTES = 2_000_000


@router.post("/projects/{pid}/genai/import")
async def genai_import(request: Request, pid: int, db: Session = Depends(get_db),
                       file: UploadFile = File(None)):
    redir = require_user(request)
    if redir:
        return redir
    project = owned_project(db, pid, request)
    if not project:
        return RedirectResponse("/?notice=not_found", status_code=303)
    if file is None:
        return RedirectResponse(f"/projects/{pid}?genai=error", status_code=303)
    raw = await file.read(GENAI_MAX_BYTES + 1)
    if len(raw) > GENAI_MAX_BYTES:
        return RedirectResponse(f"/projects/{pid}?genai=too_big", status_code=303)

    from app.core.imports import genai_csv
    from app.db.models import GenAiDaily
    import datetime as _dt
    try:
        parsed = genai_csv.parse(raw)
    except genai_csv.ImportError_:
        return RedirectResponse(f"/projects/{pid}?genai=error", status_code=303)
    if not parsed.rows:
        return RedirectResponse(f"/projects/{pid}?genai=empty", status_code=303)

    dates = []
    for r in parsed.rows:
        try:
            d = _dt.datetime.strptime(str(r.get("date", ""))[:10], "%Y-%m-%d")
        except ValueError:
            continue
        dates.append(d)
        db.query(GenAiDaily).filter(GenAiDaily.project_id == project.id,
                                    GenAiDaily.date == d).delete()
        db.add(GenAiDaily(project_id=project.id, date=d,
                          clicks=int(r.get("clicks", 0) or 0),
                          impressions=int(r.get("impressions", 0) or 0),
                          ctr=float(r.get("ctr", 0) or 0)))
    if not dates:
        db.rollback()
        return RedirectResponse(f"/projects/{pid}?genai=error", status_code=303)
    db.commit()
    return RedirectResponse(f"/projects/{pid}?genai={len(dates)}", status_code=303)


@router.get("/projects/{pid}/genai")
def genai_page(request: Request, pid: int, db: Session = Depends(get_db)):
    redir = require_user(request)
    if redir:
        return redir
    project = owned_project(db, pid, request)
    if not project:
        return RedirectResponse("/?notice=not_found", status_code=303)
    from app.db.models import GenAiDaily
    rows = (db.query(GenAiDaily).filter_by(project_id=project.id)
            .order_by(GenAiDaily.date.desc()).limit(60).all())
    from app.main import templates
    return templates.TemplateResponse(request, "genai.html", ctx(
        request, db, project=project, rows=rows,
        total_clicks=sum(r.clicks or 0 for r in rows),
        total_impressions=sum(r.impressions or 0 for r in rows),
        page_title=i18n.t("genai.title", lang_of(request))))

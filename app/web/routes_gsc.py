"""Phase 2 web routes: Google connect flow, sync, weekly tasks, dashboard."""
import datetime as dt
import json
import logging as _log
import threading
import time as _time
import httpx
from fastapi import APIRouter, Request, Depends, Form, UploadFile, File
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy.orm import Session
from sqlalchemy import func, select
from itsdangerous import URLSafeSerializer, BadSignature
from app.db.session import get_db, SessionLocal
from app.db.models import Project, Connection, Task, CrawlRun, Issue, Page
from app.config import get_settings
from app.core.gsc import google as g
from app.core import tracking
from app.core.gsc.conn import newest_gsc
from app.core.ga4 import google as ga4
from app.core.crypto import encrypt_secret
from app.core.gsc.sync import attempt_sync, sync_project
from app.core.opportunities.finders import collect as collect_opportunities
from app.core.planner.weekly import generate_weekly_tasks, iso_week
from app.core.planner.dashboard import health_score, daily_series, delta_of
from . import auth
from app import i18n
from .routes import (ctx, require_user, owned_project, plan_limits, service_gate,
                     _page_context,
                     is_free_user, lang_of)

# A daily sync that has not run for this long is late enough to say so on the
# card: the 06:00 job lives in a free instance that can be asleep at 06:00.
STALE_SYNC_HOURS = 26

router = APIRouter()


def _state_signer():
    return URLSafeSerializer(get_settings().secret_key, salt="gsc-oauth")


def _redirect_uri(request: Request) -> str:
    return str(request.base_url).rstrip("/") + "/oauth/google/callback"


def _gsc_connection(db: Session, pid: int):
    # Newest row by id, from the one shared reader: the connections page used
    # to take whatever came last out of an unordered query (Ahmed, 10 Dec).
    return newest_gsc(db, pid)


@router.get("/projects/{pid}/connect/google")
def connect_google(request: Request, pid: int, write: int = 0, db: Session = Depends(get_db)):
    redir = require_user(request)
    if redir:
        return redir
    if not g.configured():
        return HTMLResponse("Google OAuth is not configured (GOOGLE_CLIENT_ID/SECRET).",
                            status_code=500)
    if not owned_project(db, pid, request):
        return RedirectResponse("/", status_code=303)
    state = _state_signer().dumps({"pid": pid})
    return RedirectResponse(g.auth_url(_redirect_uri(request), state, write=bool(write)),
                            status_code=303)


log = _log.getLogger(__name__)


def _pid_from_state(state: str):
    """The project id inside a signed state value, or None when it is not ours."""
    try:
        return _state_signer().loads(state)["pid"]
    except Exception:  # noqa: BLE001 - a bad state is the same as no state
        return None


def _fail(pid, code: str):
    """Send the user back to the page with the button, with a named reason."""
    target = f"/projects/{pid}/connections?err={code}" if pid else f"/?err={code}"
    return RedirectResponse(target, status_code=303)


@router.get("/oauth/google/callback")
def google_callback(request: Request, code: str = "", state: str = "",
                    error: str = "", error_description: str = "",
                    db: Session = Depends(get_db)):
    redir = require_user(request)
    if redir:
        return redir
    if error or not code:
        # Say why. Google sends error=access_denied when the consent screen
        # blocks the account (an app left in Testing only admits its test
        # users), and the user has to know that, not land on a blank home page.
        log.warning("gsc oauth denied: %s %s", error or "(no code)", error_description or "")
        pid = _pid_from_state(state)
        return _fail(pid, "gsc_denied")
    try:
        pid = _state_signer().loads(state)["pid"]
    except BadSignature:
        return _fail(None, "gsc_badstate")
    if not owned_project(db, pid, request):
        return RedirectResponse("/", status_code=303)
    try:
        tokens = g.exchange_code(code, _redirect_uri(request))
    except Exception as exc:  # noqa: BLE001 - a failed exchange is a page error, not a 500
        log.warning("gsc token exchange failed: %s", exc.__class__.__name__)
        return _fail(pid, "gsc_exchange")
    tokens["email"] = g.account_email(tokens.get("access_token", ""))
    try:
        sites = g.list_sites(tokens["access_token"])
    except Exception as exc:  # noqa: BLE001
        log.warning("gsc sites listing failed: %s", exc.__class__.__name__)
        return _fail(pid, "gsc_api")
    if not sites:
        return _fail(pid, "gsc_nosites")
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


@router.get("/projects/{pid}/connect/ga4")
def connect_ga4(request: Request, pid: int, db: Session = Depends(get_db)):
    """Google Analytics 4, read-only. Connect only: no reports read yet."""
    redir = require_user(request)
    if redir:
        return redir
    if not ga4.configured():
        return HTMLResponse("Google OAuth is not configured (GOOGLE_CLIENT_ID/SECRET).",
                            status_code=500)
    if not owned_project(db, pid, request):
        return RedirectResponse("/", status_code=303)
    state = _state_signer().dumps({"pid": pid, "svc": "ga4"})
    return RedirectResponse(ga4.auth_url(_redirect_uri(request).replace(
        "/oauth/google/callback", "/oauth/google/ga4/callback"), state), status_code=303)


@router.get("/oauth/google/ga4/callback")
def ga4_callback(request: Request, code: str = "", state: str = "",
                 error: str = "", error_description: str = "",
                 db: Session = Depends(get_db)):
    redir = require_user(request)
    if redir:
        return redir
    if error or not code:
        log.warning("ga4 oauth denied: %s %s", error or "(no code)", error_description or "")
        return _fail(_pid_from_state(state), "ga4_denied")
    try:
        pid = _state_signer().loads(state)["pid"]
    except BadSignature:
        return _fail(None, "ga4_badstate")
    if not owned_project(db, pid, request):
        return RedirectResponse("/", status_code=303)
    try:
        tokens = ga4.exchange_code(code, _redirect_uri(request).replace(
            "/oauth/google/callback", "/oauth/google/ga4/callback"))
    except Exception as exc:  # noqa: BLE001 - a failed exchange is a page error
        log.warning("ga4 token exchange failed: %s", exc.__class__.__name__)
        return _fail(pid, "ga4_exchange")
    tokens["email"] = ga4.account_email(tokens.get("access_token", ""))
    conn = (db.query(Connection).filter_by(project_id=pid, type="ga4").first()
            or Connection(project_id=pid, type="ga4"))
    conn.encrypted_credentials = ga4.creds_to_encrypted(tokens)
    conn.scopes = tokens.get("scope", ga4.SCOPE)
    conn.status = "active"
    conn.sync_error = None
    db.add(conn)
    db.commit()
    return RedirectResponse(f"/projects/{pid}/connections?ga4=connected", status_code=303)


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
    if request.query_params.get("next") == "overview":
        return RedirectResponse(f"/projects/{pid}/overview?notice=synced", status_code=303)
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


# (project, crawl run, language) -> summary. A done run is immutable.
_TECH_CACHE: dict = {}


def _technical_summary(db: Session, pid: int, lang: str, run=None):
    """Last finished crawl -> technical health score + top issue groups.

    Runs without any Google connection: the technical audit is the part of the
    product that works from the first crawl, so the dashboard must show it even
    when Search Console is not connected yet (Kareem round 5)."""
    from app.core.reports.report import health_score as tech_score, SEVERITY_ORDER
    from app.core.audit.base import REGISTRY
    if run is None:
        run = (db.query(CrawlRun).filter_by(project_id=pid, status="done")
               .order_by(CrawlRun.id.desc()).first())
    if not run:
        return None
    # A finished run never changes, so its summary never changes - but a run
    # CAN be run again: a resume reuses the same row and the same id, so keying
    # on the id alone served 8 December's summary for a scan that finished
    # today, date and all (parent, 2026-12-10). finished_at is the stamp of the
    # run that produced these numbers, so it belongs in the key.
    # Keeping the summary in process takes three round trips off every
    # overview and dashboard view (Fathi, 2026-12-07: 333-418ms per view).
    _ck = (pid, run.id, lang, run.finished_at)
    _hit = _TECH_CACHE.get(_ck)
    if _hit is not None:
        return _hit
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
        top.append({"label": label, "severity": sev, "n": n, "id": check_id})
    score = tech_score(by_sev, run.pages_count or 0)
    # item 59: the technical score carries a direction badge, but only against a
    # real earlier crawl of the same project. No earlier crawl -> no badge, never
    # a made-up change (parent, 2026-12-06).
    prev_run = (db.query(CrawlRun).filter_by(project_id=pid, status="done")
                .filter(CrawlRun.id < run.id).order_by(CrawlRun.id.desc()).first())
    prev_score = _run_score(db, prev_run, tech_score) if prev_run else None
    # The card speaks the same three words the issues page uses: «عالية» is
    # critical+high, «منخفضة» is low+info. Before this, 120 rows stored as
    # "info" were counted by the issues page and invisible on the card
    # (Fathi, 2026-12-07, N5: 10058 against 10178).
    bands = {"high": by_sev.get("critical", 0) + by_sev.get("high", 0),
             "medium": by_sev.get("medium", 0),
             "low": by_sev.get("low", 0) + by_sev.get("info", 0)}
    out = {"score": score, "by_sev": by_sev, "bands": bands, "top": top,
           "groups": list(groups.keys()),
           "run_id": run.id, "pages": run.pages_count or 0,
           "delta": delta_of(score, prev_score) if prev_score is not None else None}
    if len(_TECH_CACHE) > 256:
        _TECH_CACHE.clear()
    _TECH_CACHE[_ck] = out
    return out


def _run_score(db: Session, run, tech_score):
    """Technical score of one finished crawl run, same formula as the card."""
    rows = (db.query(Issue.severity, func.count(Issue.id))
            .filter(Issue.crawl_run_id == run.id)
            .group_by(Issue.severity).all())
    return tech_score({sev: n for sev, n in rows}, run.pages_count or 0)


def _geo_card(db, pid: int, lang: str):
    """The unified GEO score, shaped for the dashboard card (R139)."""
    import re as _re
    from .routes_aeo import geo_for_ui
    card = geo_for_ui(db, pid, lang)
    # The gap labels carried an English term in brackets inside Arabic copy
    # («(citation density)»); the dashboard shows the plain phrase only.
    if isinstance(card, dict) and card.get("gaps"):
        card["gaps"] = [_re.sub(r"\s*\([^)]*\)", "", str(g)).strip()
                        for g in card["gaps"]]
    return card


def _crawl_partial(db, user, project, run) -> tuple:
    """(cap, partial) for the dashboard: a scan that stopped at the cap is partial.

    A crawl that reached the project's page cap did not see the whole site, and
    the dashboard used to print its page count as if it had. The note says so
    in words, next to the count it belongs to (parent, 8 December).
    """
    try:
        from app.core.crawler.cap import crawl_cap as _cap_eff
        cap = _cap_eff(db, user, project) if run is not None else 0
    except Exception:  # noqa: BLE001 - a missing cap must not break the dashboard
        cap = 0
    pages = (run.pages_count or 0) if run is not None else 0
    return cap, bool(cap and pages >= cap)


@router.get("/projects/{pid}/dashboard", response_class=HTMLResponse)
def dashboard(request: Request, pid: int, db: Session = Depends(get_db)):
    redir = require_user(request)
    if redir:
        return redir
    from app.main import templates
    _t0 = _time.perf_counter()
    user, project, run_dash, _ = _page_context(db, request, pid,
                                              run_done_only=True)
    if not project:
        return RedirectResponse("/", status_code=303)
    gate = service_gate(request, db, "svc_gsc")
    if gate:
        return gate
    conn = _gsc_connection(db, pid)
    limits = plan_limits(user)
    _t_ctx = _time.perf_counter()
    tasks = []
    if limits["tasks"]:
        tasks = (db.query(Task).filter_by(project_id=pid, week=iso_week())
                 .order_by(Task.impact.desc(), Task.effort).all())
    tech = _technical_summary(db, pid, lang_of(request), run=run_dash)
    _t_tech = _time.perf_counter()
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
    _t_queries = _time.perf_counter()
    # Market volume, read from the cache only: the page never waits on Bing.
    # A term with no cached row gets «غير متاح», never a zero (2026-12-06).
    volumes = {}
    if top_queries:
        from app.db.models import KeywordVolume
        terms = [q.query for q in top_queries]
        for v in (db.query(KeywordVolume)
                  .filter(KeywordVolume.project_id == pid, KeywordVolume.term.in_(terms))
                  .order_by(KeywordVolume.week.desc()).all()):
            volumes.setdefault(v.term, v)
    _t_vols = _time.perf_counter()
    _log.getLogger("uvicorn.error").info(
        "dashboard pid=%s ctx=%.0fms tech=%.0fms queries=%.0fms vols=%.0fms pre=%.0fms",
        pid, (_t_ctx - _t0) * 1000, (_t_tech - _t_ctx) * 1000,
        (_t_queries - _t_tech) * 1000, (_t_vols - _t_queries) * 1000,
        (_time.perf_counter() - _t0) * 1000)
    _dash_cap, crawl_partial = _crawl_partial(db, user, project, run_dash)
    return templates.TemplateResponse(
        request, "dashboard.html",
        ctx(request, db, project=project, connection=conn, tasks=tasks,
            crawl_cap=_dash_cap, crawl_partial=crawl_partial,
            top_queries=top_queries, volumes=volumes,
            locked_tasks=not limits["tasks"], tech=tech,
            tech_scan_at=_dash_scan_at(db, pid, lang_of(request)),
            page_title=i18n.t("dash.title", lang_of(request)),
            health=_cached(("health", pid), lambda: health_score(db, pid)),
            series=_cached(("series", pid), lambda: daily_series(db, pid)),
            geo=_geo_card(db, pid, lang_of(request))))


def _zx_nav(pid: int):
    nav = [{"key": "overview", "href": f"/projects/{pid}/overview"},
           {"key": "issues", "href": f"/projects/{pid}/issues"},
           {"key": "opps", "href": f"/projects/{pid}/opportunities"},
           {"key": "keywords", "href": f"/projects/{pid}/keywords"},
           {"key": "reports", "href": f"/projects/{pid}/report"}]
    return nav, nav[:4] + [{"key": "more", "href": "/"}]


# Every issue row that carries a measured number shows the number and its
# limit next to it (parent, 2026-12-08). One label table, both languages.
_ISSUE_FACT_LABELS = {
    "ms": ("الزمن المقاس", "Measured", "ms"),
    "limit_ms": ("الحد المسموح", "Limit", "ms"),
    "count": ("العدد", "Count", ""),
}


def _issue_facts(db, run_id: int, check_id: str, lang: str) -> list:
    """The measured numbers behind a check, ready to render beside it."""
    row = (db.query(Issue.details).filter(Issue.crawl_run_id == run_id,
                                          Issue.check_id == check_id).first())
    details = row[0] if row and isinstance(row[0], dict) else {}
    facts = []
    for key, (label_ar, label_en, unit) in _ISSUE_FACT_LABELS.items():
        value = details.get(key)
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            facts.append({"label": label_ar if lang == "ar" else label_en,
                          "value": value, "unit": unit})
    return facts


@router.get("/projects/{pid}/pages/{page_id}", response_class=HTMLResponse)
def page_score(request: Request, pid: int, page_id: int,
               db: Session = Depends(get_db)):
    """One page's own score, on the same curve the site score uses.

    Everything here is measured per page and already in the database; the only
    thing that was missing was a screen that turns it into one number a person
    can act on (parent, 2026-12-12). One page means pages=1 in the same
    health_score curve, so a page score and the site score are the same unit.
    """
    redir = require_user(request)
    if redir:
        return redir
    from app.main import templates
    from app.core.reports.report import health_score
    from app.core.audit.base import REGISTRY
    from app.core.audit.platform_fixes import platform_fix
    from app.core.reports.report import SEVERITY_ORDER as _SEV
    project = owned_project(db, pid, request)
    if not project:
        return RedirectResponse("/", status_code=303)
    page = db.query(Page).filter_by(id=page_id).first()
    if not page or page.crawl_run_id is None:
        return RedirectResponse(f"/projects/{pid}/issues", status_code=303)
    run = db.query(CrawlRun).filter_by(id=page.crawl_run_id).first()
    if run is None or run.project_id != pid:
        return RedirectResponse(f"/projects/{pid}/issues", status_code=303)
    lang = lang_of(request)
    rows = (db.query(Issue.check_id, Issue.severity, func.count(Issue.id))
            .filter(Issue.crawl_run_id == run.id, Issue.page_id == page.id)
            .group_by(Issue.check_id, Issue.severity).all())
    rank = {v: i for i, v in enumerate(_SEV)}
    by_sev: dict[str, int] = {}
    issues = []
    for cid, sev, n in rows:
        by_sev[sev] = by_sev.get(sev, 0) + n
        chk = REGISTRY.get(cid)
        issues.append({
            "id": cid, "sev": sev, "n": n,
            "label": ((chk.title_ar if lang == "ar" else chk.title_en) if chk else cid),
            "why": ((chk.explain_ar if lang == "ar" else chk.explain_en) if chk else ""),
            "fix": ((chk.fix_ar if lang == "ar" else chk.fix_en) if chk else ""),
            "platform_fix": platform_fix(cid, project.platform or "", lang),
        })
    issues.sort(key=lambda i: (rank.get(i["sev"], 99), -i["n"]))
    score = health_score(by_sev, 1) if by_sev else 100
    bands = {"high": sum(n for sev, n in by_sev.items() if sev in ("critical", "high")),
             "medium": by_sev.get("medium", 0),
             "low": by_sev.get("low", 0) + by_sev.get("info", 0)}
    title = (page.title or "").strip()
    desc = (page.meta_description or "").strip()
    # page.schema_json is the list of parsed JSON-LD documents, so the types
    # are collected by walking it: a nested @graph holds most of them.
    types: list[str] = []

    def _collect(node, depth: int = 0) -> None:
        if depth > 6 or not node:
            return
        if isinstance(node, list):
            for item in node:
                _collect(item, depth + 1)
            return
        if isinstance(node, dict):
            t = node.get("@type")
            if isinstance(t, str):
                types.append(t)
            elif isinstance(t, list):
                types.extend(str(x) for x in t)
            for v in node.values():
                if isinstance(v, (dict, list)):
                    _collect(v, depth + 1)

    _collect(page.schema_json)
    types = sorted(set(types))
    facts = [
        {"key": "status", "ok": (page.status_code or 0) < 400,
         "value": str(page.status_code or "—")},
        {"key": "title", "ok": 15 <= len(title) <= 60,
         "value": f"{len(title)}" if title else "0"},
        {"key": "desc", "ok": 70 <= len(desc) <= 160,
         "value": f"{len(desc)}" if desc else "0"},
        {"key": "h1", "ok": (page.h1_count or 0) == 1,
         "value": str(page.h1_count or 0)},
        {"key": "words", "ok": (page.word_count or 0) >= 300,
         "value": str(page.word_count or 0)},
        {"key": "load", "ok": (page.load_ms or 0) <= 2000,
         "value": str(page.load_ms or "—")},
        {"key": "imgs", "ok": (page.images_without_alt or 0) == 0,
         "value": str(page.images_without_alt or 0)},
        {"key": "schema", "ok": bool(types),
         "value": ", ".join(str(t) for t in types[:6]) or "—"},
    ]
    nav, nav_tabs = _zx_nav(pid)
    return templates.TemplateResponse(
        request, "page_score.html",
        ctx(request, db, project=project, page=page, run=run, score=score,
            issues=issues, facts=facts, bands=bands, lang_sel=lang,
            nav=nav, nav_tabs=nav_tabs, nav_current="issues",
            page_title=(title or page.url)))


@router.get("/projects/{pid}/issues", response_class=HTMLResponse)
def issues_zx(request: Request, pid: int, db: Session = Depends(get_db)):
    """Redesigned issues list (design section 2): severity filter, rows, detail panel."""
    redir = require_user(request)
    if redir:
        return redir
    from app.main import templates
    from app.core.audit.base import REGISTRY
    from app.core.audit.platform_fixes import platform_fix
    from app.core.reports.report import SEVERITY_ORDER
    project = owned_project(db, pid, request)
    if not project:
        return RedirectResponse("/", status_code=303)
    lang = lang_of(request)
    user = auth.current_user_obj(request, db)
    run = (db.query(CrawlRun).filter_by(project_id=pid, status="done")
           .order_by(CrawlRun.id.desc()).first())
    rows = []
    if run:
        rows = (db.query(Issue.check_id, Issue.severity, func.count(Issue.id))
                .filter(Issue.crawl_run_id == run.id)
                .group_by(Issue.check_id, Issue.severity).all())
    rank = {v: i for i, v in enumerate(SEVERITY_ORDER)}
    groups = []
    for cid, sev, n in sorted(rows, key=lambda r: (rank.get(r[1], 99), -r[2], r[0])):
        chk = REGISTRY.get(cid)
        groups.append({"id": cid, "sev": sev, "n": n,
                       "label": ((chk.title_ar if lang == "ar" else chk.title_en) if chk else cid)})
    band = {"high": ("critical", "high"), "medium": ("medium",), "low": ("low", "info")}
    sev_sel = request.query_params.get("sev", "all")
    if sev_sel not in band:
        sev_sel = "all"
    counts = {"all": sum(g["n"] for g in groups)}
    for k, members in band.items():
        counts[k] = sum(g["n"] for g in groups if g["sev"] in members)
    shown = [g for g in groups if sev_sel == "all" or g["sev"] in band[sev_sel]]
    sel_id = request.query_params.get("check", "")
    detail = None
    sel = next((g for g in groups if g["id"] == sel_id), None)
    if sel:
        chk = REGISTRY.get(sel["id"])
        urls = []
        seen = set()
        for (d, pg_id) in (db.query(Issue.details, Issue.page_id)
                           .filter(Issue.crawl_run_id == run.id,
                                   Issue.check_id == sel["id"]).limit(50).all()):
            if not isinstance(d, dict):
                continue
            u = d.get("url")
            if not u or u in seen:
                continue
            seen.add(u)
            # A check that knows which field is wrong says so per page, so the
            # fix task can name the field instead of re-reading the page
            # (parent, 2026-12-12). Checks without fields keep a bare URL.
            fields = d.get("fields_ar" if lang == "ar" else "fields_en") \
                or d.get("fields") or []
            urls.append({"url": u, "page_id": pg_id,
                         "fields": [str(f) for f in fields if f]})
        facts = _issue_facts(db, run.id, sel["id"], lang)
        detail = {"g": sel, "urls": urls, "facts": facts,
                  "why": (chk.explain_ar if lang == "ar" else chk.explain_en) if chk else "",
                  "fix": (chk.fix_ar if lang == "ar" else chk.fix_en) if chk else "",
                  "platform_fix": platform_fix(sel["id"], project.platform or "", lang)}
    nav, nav_tabs = _zx_nav(pid)
    last_scan = _cairo_dt(run.finished_at, lang) if run and run.finished_at else ""
    return templates.TemplateResponse(
        request, "issues_zx.html",
        ctx(request, db, project=project, groups=shown, counts=counts, sev_sel=sev_sel,
            detail=detail, has_run=bool(run), last_scan=last_scan,
            nav=nav, nav_tabs=nav_tabs, nav_current="issues",
            page_title=i18n.t("zx.nav.issues", lang)))


KW_PAGE_SIZE_DEFAULT = 50
KW_PAGE_PULL_DEFAULT = 25
KW_PAGE_PULL_COOLDOWN = 300
# A pull is one Bing request per term, so a project with hundreds of queries
# runs off the request; below this count it stays inline and reports numbers.
KW_VOLUME_INLINE_MAX = 40
# One Bing request per term: pace them, and pause before a retry.
KW_VOLUME_PAUSE_S = 0.4
KW_VOLUME_RETRY_PAUSE_S = 2.0
_kw_page_pulls: dict = {}
_kw_page_lock = threading.Lock()


KW_TRENDS_MAX = 20          # one Google request per term: keep the page pull small
KW_TRENDS_PAUSE_S = 1.0
_kw_trends_pulls: dict = {}


def _kw_trends_sync(db, pid: int, terms: list):
    """Store Google Trends interest for these terms; return (stored, failed).

    One request per term, paced, and a failure is counted instead of stored as
    a zero: an index we did not get must never read as "no demand".
    """
    import datetime as _dt
    from app.core.connectors import trends as _trends
    from app.db.models import KeywordTrend
    stored = failed = 0
    for term in terms:
        try:
            value = _trends.interest(term)
        except Exception:  # noqa: BLE001 - one bad term never stops the rest
            failed += 1
            continue
        row = (db.query(KeywordTrend)
               .filter(KeywordTrend.project_id == pid, KeywordTrend.term == term)
               .first())
        if row is None:
            row = KeywordTrend(project_id=pid, term=term)
            db.add(row)
        row.interest = int(value)
        row.source = "Google Trends"
        row.fetched_at = _dt.datetime.utcnow()
        db.commit()
        stored += 1
        _time.sleep(KW_TRENDS_PAUSE_S)
    return stored, failed


def _kw_page_size(db, pid: int) -> int:
    """Rows per page, read from the project settings.

    The tab used to stop at 100 rows with no pager, so every query past the
    hundredth was unreachable on screen even though the data was stored.
    """
    from app.core import projsettings
    try:
        n = int(projsettings.get_value(db, pid, "kw_page_size",
                                       str(KW_PAGE_SIZE_DEFAULT)) or KW_PAGE_SIZE_DEFAULT)
    except (TypeError, ValueError):
        n = KW_PAGE_SIZE_DEFAULT
    return max(10, min(200, n))


def _kw_terms_max(db, pid: int) -> int:
    """The ceiling on how many terms one pull may ask about.

    It used to be a hard 50, so a project with 489 queries could never cover
    more than 50 of them in one pull (parent, 2026-12-08). The ceiling is a
    project setting, never a guess, and only bounds one request run.
    """
    from app.core import projsettings
    try:
        n = int(projsettings.get_value(db, pid, "kw_volume_terms_max", "1000") or 1000)
    except (TypeError, ValueError):
        n = 1000
    return max(1, min(2000, n))


def _kw_pull_max(db, pid: int) -> int:
    """How many terms one page pull may ask Bing about.

    A pull is one request per term and the free instance is a single process,
    so the ceiling is a project setting, never a guess.
    """
    from app.core import projsettings
    try:
        n = int(projsettings.get_value(db, pid, "kw_volume_page_max",
                                       str(KW_PAGE_PULL_DEFAULT)) or KW_PAGE_PULL_DEFAULT)
    except (TypeError, ValueError):
        n = KW_PAGE_PULL_DEFAULT
    return max(1, min(_kw_terms_max(db, pid), n))


def _kw_rows(db, pid: int) -> list:
    """One row per query in the window, built from stored Search Console rows."""
    from app.db.models import GscQuery
    from app.core.opportunities.finders import _window_start
    since = _window_start()
    agg = (db.query(GscQuery.query, GscQuery.page,
                    func.sum(GscQuery.clicks), func.sum(GscQuery.impressions),
                    func.avg(GscQuery.position))
           .filter(GscQuery.project_id == pid, GscQuery.date >= since)
           .group_by(GscQuery.query, GscQuery.page).all())
    by_q: dict = {}
    for q, page, c, i, pos in agg:
        d = by_q.setdefault(q, {"query": q, "clicks": 0, "imps": 0, "pos": [],
                                "page": None, "page_imps": -1})
        d["clicks"] += c or 0
        d["imps"] += i or 0
        d["pos"].append(pos or 0)
        if (i or 0) > d["page_imps"]:
            d["page"], d["page_imps"] = page, (i or 0)
    rows = []
    for d in by_q.values():
        pos = sum(d["pos"]) / len(d["pos"]) if d["pos"] else None
        rows.append({"query": d["query"], "clicks": d["clicks"], "imps": d["imps"],
                     "pos": round(pos, 1) if pos else None, "page": d["page"],
                     "near": bool(pos and 11 <= pos <= 20)})
    return rows


def _kw_tracked(db, pid: int) -> list:
    """The keywords the project tracks beyond what Google reported (item 81).

    Each row carries the latest Bing number stored for that term, so a tracked
    idea shows a measurement once one exists and never a zero in its place.
    """
    from app.db.models import ProjectKeyword, KeywordVolume
    rows = (db.query(ProjectKeyword)
            .filter(ProjectKeyword.project_id == pid)
            .order_by(ProjectKeyword.id).all())
    if not rows:
        return []
    vols: dict = {}
    for v in (db.query(KeywordVolume)
              .filter(KeywordVolume.project_id == pid,
                      KeywordVolume.term.in_([r.term for r in rows]))
              .order_by(KeywordVolume.week.desc()).all()):
        vols.setdefault(v.term, v)
    return [{"term": r.term, "source": r.source, "vol": vols.get(r.term)}
            for r in rows]


def _kw_page_rows(rows: list, flt: str, cap, page: int, page_size: int) -> dict:
    """Filter, sort, apply the plan cap, then cut the page the user asked for.

    The plan cap stays the plan's own limit; what changed is that the list is
    no longer cut at a fixed 100, and the numbers the page prints (from/to/of)
    are the ones it actually shows.
    """
    shown = [r for r in rows if r["near"]] if flt == "near" else list(rows)
    shown.sort(key=lambda r: -r["imps"])
    capped = bool(cap) and len(shown) > cap
    if cap:
        shown = shown[:cap]
    filtered_n = len(shown)
    pages = max(1, (filtered_n + page_size - 1) // page_size)
    page = max(1, min(page, pages))
    start = (page - 1) * page_size
    chunk = shown[start:start + page_size]
    return {"rows": chunk, "page": page, "pages": pages, "page_size": page_size,
            "start": start, "end": start + len(chunk), "filtered_n": filtered_n,
            "capped": capped}


@router.get("/projects/{pid}/keywords", response_class=HTMLResponse)
def keywords_zx(request: Request, pid: int, db: Session = Depends(get_db)):
    """Quick Wins keywords tab (design section 2.3): real Search Console numbers only."""
    redir = require_user(request)
    if redir:
        return redir
    from app.main import templates
    from app.core.opportunities.finders import WINDOW_DAYS
    project = owned_project(db, pid, request)
    if not project:
        return RedirectResponse("/", status_code=303)
    lang = lang_of(request)
    user = auth.current_user_obj(request, db)
    limits = plan_limits(user)
    rows = _kw_rows(db, pid)
    total = len(rows)
    near_n = sum(1 for r in rows if r["near"])
    flt = request.query_params.get("f", "near")
    if flt not in ("near", "all"):
        flt = "near"
    try:
        page_no = int(request.query_params.get("page", "1") or 1)
    except (TypeError, ValueError):
        page_no = 1
    pg = _kw_page_rows(rows, flt, limits.get("queries"), page_no, _kw_page_size(db, pid))
    shown = pg["rows"]
    capped = pg["capped"]
    # Keyword ideas from the same queries (item 81): the module recombines what
    # people actually typed. Nothing is stored, so the tab is a live view of the
    # data, and a project with no queries simply shows no ideas.
    try:
        from app.core.keywords.expand import expand as _expand
        ideas = _expand(db, pid, max_ideas=40)
    except Exception:  # noqa: BLE001 - an idea list must never break the tab
        ideas = []
    # Market volume per term, read from the cache only: the tab never waits on
    # Bing. A term with no stored row shows «غير متاح», never a zero.
    vols: dict = {}
    if shown:
        from app.db.models import KeywordVolume
        for v in (db.query(KeywordVolume)
                  .filter(KeywordVolume.project_id == pid,
                          KeywordVolume.term.in_([r["query"] for r in shown]))
                  .order_by(KeywordVolume.week.desc()).all()):
            vols.setdefault(v.term, v)
    for r in shown:
        r["vol"] = vols.get(r["query"])
    vol_have = sum(1 for r in shown if r["vol"])
    # Google Autocomplete as a demand signal per term (parent, 2026-12-08):
    # stored and shown next to the number, never instead of it.
    sigs: dict = {}
    if shown:
        from app.db.models import KeywordSignal
        for _s in (db.query(KeywordSignal)
                   .filter(KeywordSignal.project_id == pid,
                           KeywordSignal.term.in_([r["query"] for r in shown])).all()):
            sigs[_s.term] = _s
    for _r in shown:
        _r["sig"] = sigs.get(_r["query"])
    # Google Trends index per term: free, keyless, and never a volume.
    trends: dict = {}
    if shown:
        from app.db.models import KeywordTrend
        for _t in (db.query(KeywordTrend)
                   .filter(KeywordTrend.project_id == pid,
                           KeywordTrend.term.in_([r["query"] for r in shown])).all()):
            trends[_t.term] = _t
    for _r in shown:
        _r["trend"] = trends.get(_r["query"])
    from app.db.models import KeywordTrend as _KT
    trend_total_have = (db.query(func.count(func.distinct(_KT.term)))
                        .filter(_KT.project_id == pid).scalar() or 0)
    # How much of the whole tab has a real Bing number, not only this page.
    from app.db.models import KeywordVolume as _KV
    vol_total_have = (db.query(func.count(func.distinct(_KV.term)))
                      .filter(_KV.project_id == pid).scalar() or 0)
    from app.core.serp import budget as _serp_budget
    from app.db.models import SerpSnapshot
    serp_connected = bool(_serp_key(db, pid))
    _snaps = {}
    if shown:
        for _s in (db.query(SerpSnapshot)
                   .filter(SerpSnapshot.project_id == pid,
                           SerpSnapshot.keyword.in_([r["query"] for r in shown])).all()):
            _snaps[_s.keyword] = _s
    for _r in shown:
        _r["serp"] = _snaps.get(_r["query"])
    _serp_lim = _serp_budget.limits(db, pid)
    serp_budget = {"today": _serp_budget.used_today(db, pid),
                   "daily": _serp_lim["daily_cap"],
                   "month": _serp_budget.used_month(db, pid),
                   "monthly": _serp_lim["monthly_cap"],
                   "ttl_days": _serp_lim["ttl_days"]}
    tracked = _kw_tracked(db, pid)
    nav, nav_tabs = _zx_nav(pid)
    return templates.TemplateResponse(
        request, "keywords_zx.html",
        ctx(request, db, project=project, rows=shown, total=total, near_n=near_n, flt=flt,
            window_days=WINDOW_DAYS, capped=capped, ideas=ideas, tracked=tracked,
            page_no=pg["page"], page_count=pg["pages"],
            row_from=(pg["start"] + 1) if shown else 0, row_to=pg["end"],
            filtered_n=pg["filtered_n"], vol_have=vol_have,
            vol_missing=len(shown) - vol_have,
            vol_total_have=vol_total_have, vol_total=total,
            trend_total_have=trend_total_have,
            vol_throttled=kw_throttle_age(db, pid),
            vol_terms=min(_kw_terms_limit(db, pid), _kw_terms_max(db, pid)),
            vol_terms_max=_kw_terms_max(db, pid),
            bing_connected=bool(_bing_key(db, pid)),
            serp_connected=serp_connected, serp_budget=serp_budget,
            connection=_gsc_connection(db, pid),
            nav=nav, nav_tabs=nav_tabs, nav_current="keywords",
            page_title=i18n.t("zx.nav.keywords", lang)))



@router.post("/projects/{pid}/keywords/trends")
def keywords_trends(request: Request, pid: int, db: Session = Depends(get_db),
                    f: str = Form("near"), page: str = Form("1")):
    """Pull the free Google Trends index for the terms on this page (item 82).

    Trends needs no key, so this keeps a demand reading available while the
    Bing account is throttled. It runs off the request: one Google call per
    term on a single free instance is slow, and a page must never wait on it.
    """
    if not auth.current_user(request):
        return RedirectResponse("/login", status_code=303)
    project = owned_project(db, pid, request)
    if not project:
        return RedirectResponse("/", status_code=303)
    flt = f if f in ("near", "all") else "near"
    try:
        page_no = int(page)
    except (TypeError, ValueError):
        page_no = 1
    user = auth.current_user_obj(request, db)
    limits = plan_limits(user)
    pg = _kw_page_rows(_kw_rows(db, pid), flt, limits.get("queries"), page_no,
                       _kw_page_size(db, pid))
    terms = [r["query"] for r in pg["rows"]][:KW_TRENDS_MAX]
    if not terms:
        return RedirectResponse(f"/projects/{pid}/keywords?trend=0", status_code=303)
    with _kw_page_lock:
        now = _time.time()
        started = _kw_trends_pulls.get(pid)
        if started and now - started < KW_PAGE_PULL_COOLDOWN:
            return RedirectResponse(f"/projects/{pid}/keywords?trend=running",
                                    status_code=303)
        _kw_trends_pulls[pid] = now

    def job():
        session = SessionLocal()
        try:
            _kw_trends_sync(session, pid, terms)
        except Exception:  # noqa: BLE001 - a pull must never take the app down
            session.rollback()
        finally:
            session.close()
            with _kw_page_lock:
                _kw_trends_pulls.pop(pid, None)

    threading.Thread(target=job, daemon=True).start()
    return RedirectResponse(f"/projects/{pid}/keywords?trend=queued&trendn={len(terms)}",
                            status_code=303)


@router.post("/projects/{pid}/keywords/expand")
def keywords_expand(request: Request, pid: int, db: Session = Depends(get_db)):
    """Turn the keyword ideas into tracked keywords (item 81).

    The ideas come from the project's own Search Console queries, so this adds
    terms, never numbers: a term already tracked, or one Google already
    reported, is skipped instead of stored twice.
    """
    if not auth.current_user(request):
        return RedirectResponse("/login", status_code=303)
    project = owned_project(db, pid, request)
    if not project:
        return RedirectResponse("/", status_code=303)
    from app.core.keywords.expand import expand as _expand, normalize as _norm
    from app.db.models import ProjectKeyword, GscQuery
    try:
        ideas = _expand(db, pid, max_ideas=60)
    except Exception:  # noqa: BLE001 - an empty idea list is a valid answer
        ideas = []
    known = {_norm(t) for (t,) in db.query(ProjectKeyword.term)
             .filter(ProjectKeyword.project_id == pid).all()}
    known |= {_norm(q) for (q,) in db.query(GscQuery.query)
              .filter(GscQuery.project_id == pid).all() if q}
    added = dup = 0
    for idea in ideas:
        term = (idea.get("keyword") or "").strip()
        n = _norm(term) if term else ""
        if not n:
            continue
        if n in known:
            dup += 1
            continue
        db.add(ProjectKeyword(project_id=pid, term=term,
                              source=idea.get("source") or "gsc_idea"))
        known.add(n)
        added += 1
    db.commit()
    return RedirectResponse(
        f"/projects/{pid}/keywords?expanded={added}&expdup={dup}#kw-ideas",
        status_code=303)


@router.post("/projects/{pid}/keywords/add")
def keywords_add(request: Request, pid: int, db: Session = Depends(get_db),
                 term: str = Form("")):
    """One term the user typed: tracked, then priced from Bing in one step.

    Before this the only way a term entered the project was the Search Console
    expander, so a keyword Ahmed wanted a volume for had nowhere to go and the
    cell stayed «غير متاح» (2026-12-12). A duplicate is refused by name, not
    silently added twice, and a Bing miss leaves the term tracked with an
    honest «غير متاح» instead of a made-up number.
    """
    if not auth.current_user(request):
        return RedirectResponse("/login", status_code=303)
    project = owned_project(db, pid, request)
    if not project:
        return RedirectResponse("/", status_code=303)
    back = f"/projects/{pid}/keywords"
    text = (term or "").strip()[:120]
    if not text:
        return RedirectResponse(back + "?kwadd=empty", status_code=303)
    from app.core.keywords.expand import normalize as _norm
    from app.db.models import ProjectKeyword, GscQuery
    norm = _norm(text)
    known = {_norm(x) for (x,) in db.query(ProjectKeyword.term)
             .filter(ProjectKeyword.project_id == pid).all()}
    known |= {_norm(q) for (q,) in db.query(GscQuery.query)
              .filter(GscQuery.project_id == pid).all() if q}
    if norm in known:
        return RedirectResponse(back + "?kwadd=dup", status_code=303)
    db.add(ProjectKeyword(project_id=pid, term=text, source="manual"))
    db.commit()
    key = _bing_key(db, pid)
    stored = 0
    if key:
        try:
            stored, _failed = _kw_volume_sync(
                db, pid, key, [text], _kw_market(db, pid),
                (project.default_language or "ar")[:20])
        except Exception:  # noqa: BLE001 - the term is tracked either way
            stored = 0
    return RedirectResponse(back + ("?kwadd=added" if stored else "?kwadd=novolume"),
                            status_code=303)


@router.post("/projects/{pid}/keywords/expand/volume")
def keywords_expand_volume(request: Request, pid: int, db: Session = Depends(get_db)):
    """Ask Bing for the tracked keywords' volume, the same way the tab does.

    A tracked idea has no impressions of its own, so its only real number can
    come from a market pull. A term that already has one is skipped, so a batch
    stopped by the throttle still makes progress on the next click.
    """
    if not auth.current_user(request):
        return RedirectResponse("/login", status_code=303)
    project = owned_project(db, pid, request)
    if not project:
        return RedirectResponse("/", status_code=303)
    key = _bing_key(db, pid)
    if not key:
        return RedirectResponse(f"/projects/{pid}/keywords?vol=no_bing", status_code=303)
    from app.db.models import KeywordVolume, ProjectKeyword
    terms = [t for (t,) in (db.query(ProjectKeyword.term)
                            .filter(ProjectKeyword.project_id == pid)
                            .order_by(ProjectKeyword.id).all())]
    if terms:
        have = {t for (t,) in db.query(KeywordVolume.term).filter(
            KeywordVolume.project_id == pid, KeywordVolume.term.in_(terms)).all()}
        terms = [t for t in terms if t not in have][:KW_VOLUME_INLINE_MAX]
    if not terms:
        return RedirectResponse(f"/projects/{pid}/keywords?vol=0", status_code=303)
    language = (project.default_language or "ar")[:20]
    country = _kw_market(db, pid)
    stored, failed = _kw_volume_sync(db, pid, key, terms, country, language)
    try:
        _kw_suggest_sync(db, pid, terms, country)
    except Exception:  # noqa: BLE001 - a demand signal never blocks the number
        db.rollback()
    return RedirectResponse(
        f"/projects/{pid}/keywords?vol={stored}&volfail={failed}", status_code=303)


@router.get("/projects/{pid}/compare", response_class=HTMLResponse)
def compare_pages(request: Request, pid: int, q: str = "", rival: str = "",
                  db: Session = Depends(get_db)):
    """Comparing Pages (item 57): our page against the page that outranks it.

    The rival URL is supplied by the user: Google's own result order is not
    something this app can fetch without a SERP key, and a guessed competitor
    would be a made-up number. Both pages are fetched here and measured, so
    every figure on the page comes from real HTML.
    """
    redir = require_user(request)
    if redir:
        return redir
    from app.main import templates
    from app.db.models import GscQuery
    from app.core.opportunities.finders import WINDOW_DAYS, _window_start
    from app.core.compare.pages import analyze, gaps

    project = owned_project(db, pid, request)
    if not project:
        return RedirectResponse("/", status_code=303)
    lang = lang_of(request)
    since = _window_start()
    agg = (db.query(GscQuery.query, GscQuery.page,
                    func.sum(GscQuery.impressions), func.avg(GscQuery.position))
           .filter(GscQuery.project_id == pid, GscQuery.date >= since)
           .group_by(GscQuery.query, GscQuery.page).all())
    cands = []
    for query, page, imps, pos in agg:
        pos = pos or 0
        if page and 11 <= pos <= 100:
            cands.append({"query": query, "page": page, "imps": imps or 0,
                          "pos": round(pos, 1)})
    cands.sort(key=lambda r: -r["imps"])
    cands = cands[:60]

    # The keywords list averages a query's position across its pages, while the
    # candidates here are per page and capped at 11-100. A query the list calls
    # near-page-one can therefore be missing here, and the "compare with the
    # leader" link landed on an empty select. When the query is named, its best
    # page is added even outside the range: the position is Search Console's.
    picked = None
    missing_page = False
    if q and not any(c["query"] == q for c in cands):
        own = (db.query(GscQuery.query, GscQuery.page,
                        func.sum(GscQuery.impressions), func.avg(GscQuery.position))
               .filter(GscQuery.project_id == pid, GscQuery.date >= since,
                       GscQuery.query == q)
               .group_by(GscQuery.query, GscQuery.page).all())
        for _q, page, imps, pos in own:
            if not page:
                continue
            cand = {"query": _q, "page": page, "imps": imps or 0,
                    "pos": round(pos or 0, 1), "outside": True}
            if picked is None or cand["pos"] < picked["pos"]:
                picked = cand
        if picked:
            cands.insert(0, picked)
        elif own:
            # Search Console stored the query without a page, so there is no
            # page of ours to measure. Say so instead of an empty select.
            missing_page = True

    mine = theirs = rows = None
    error = ""
    if q and rival:
        our_url = next((c["page"] for c in cands if c["query"] == q), "")
        try:
            from app.core.crawler.fetch import fetch
            with httpx.Client(follow_redirects=True, timeout=15.0,
                              headers={"User-Agent": "ZuhoorBot/1.0 (+https://zuhoor.app/bot)"}) as client:
                ours_res = fetch(client, our_url) if our_url else {"html": "", "error": "no_page"}
                rival_res = fetch(client, rival)
            if ours_res.get("error") or not ours_res.get("html"):
                error = "ours"
            elif rival_res.get("error") or not rival_res.get("html"):
                error = "rival"
            else:
                mine = analyze(ours_res["html"], ours_res.get("final_url") or our_url, q)
                theirs = analyze(rival_res["html"], rival_res.get("final_url") or rival, q)
                rows = gaps(mine, theirs)
        except Exception:  # noqa: BLE001 - a failed fetch must not 500 the page
            error = "fetch"

    nav, nav_tabs = _zx_nav(pid)
    return templates.TemplateResponse(
        request, "compare_zx.html",
        ctx(request, db, project=project, cands=cands, q=q, rival=rival,
            picked=picked, missing_page=missing_page,
            mine=mine, theirs=theirs, rows=rows, error=error,
            window_days=WINDOW_DAYS, connection=_gsc_connection(db, pid),
            nav=nav, nav_tabs=nav_tabs, nav_current="keywords",
            page_title=i18n.t("zx.cmp.title", lang)))


def _readable_path(url: str) -> str:
    """The page path as a person reads it: percent-escapes decoded.

    The crawler stores URLs exactly as the site serves them, so an Arabic slug
    arrives as %d8%a7...; showing that on screen makes a working product look
    broken. The raw URL stays in the form values and the change rows, where the
    write path needs it byte for byte.
    """
    from urllib.parse import unquote, urlsplit
    try:
        parts = urlsplit(url or "")
        path = unquote(parts.path or "")
        if parts.query:
            path = f"{path}?{unquote(parts.query)}"
    except Exception:  # noqa: BLE001 - a weird URL must never break the page
        return url or ""
    return path or "/"


@router.get("/projects/{pid}/optimize", response_class=HTMLResponse)
def optimize_page(request: Request, pid: int, url: str = "",
                  db: Session = Depends(get_db)):
    """Content Optimizer (item 58): every gap on one page, in one list.

    It proposes only. Each row names the field the changes flow already edits
    and links there; the copy is written by whoever approves the change, never
    generated here.
    """
    redir = require_user(request)
    if redir:
        return redir
    from app.main import templates
    from app.db.models import Page
    from app.core.optimize.gaps import page_gaps

    project = owned_project(db, pid, request)
    if not project:
        return RedirectResponse("/", status_code=303)
    lang = lang_of(request)
    run = (db.query(CrawlRun).filter_by(project_id=pid, status="done")
           .order_by(CrawlRun.id.desc()).first())
    pages = []
    gaps = []
    chosen = None
    if run:
        # The gaps list reads five fields; loading whole Page rows pulled
        # ~13 KB per page (schema_json, shingles, extras...) for 400 rows on
        # every view. The one page that needs schema_json is fetched below.
        rows = (db.query(Page.id, Page.url, Page.title, Page.meta_description,
                         Page.h1_count, Page.word_count,
                         Page.images_without_alt)
                .filter_by(crawl_run_id=run.id)
                .order_by(Page.id).limit(400).all())
        counts = dict(db.query(Issue.page_id, func.count(Issue.id))
                      .filter(Issue.crawl_run_id == run.id)
                      .group_by(Issue.page_id).all())
        for row in rows:
            pages.append({"url": row.url, "issues": counts.get(row.id, 0),
                          "words": row.word_count or 0,
                          "label": _readable_path(row.url)})
        chosen = next((r for r in rows if r.url == url), None)
        if chosen is None and rows:
            chosen = max(rows, key=lambda r: counts.get(r.id, 0))
        if chosen is not None:
            full = db.query(Page).filter_by(id=chosen.id).first()
            if full is not None:
                chosen = full
            gaps = page_gaps(title=chosen.title, meta=chosen.meta_description,
                             h1_count=chosen.h1_count, word_count=chosen.word_count,
                             images_without_alt=chosen.images_without_alt,
                             schema_json=chosen.schema_json)
    from app.core.changes.fields import FLAG_KEY as _AF_KEY
    from app.core.projsettings import get_flag as _get_flag
    nav, nav_tabs = _zx_nav(pid)
    notice = request.query_params.get("notice") or ""
    try:
        saved_n = int(request.query_params.get("n") or 0)
    except ValueError:
        saved_n = 0
    try:
        locked_n = int(request.query_params.get("locked") or 0)
    except ValueError:
        locked_n = 0
    return templates.TemplateResponse(
        request, "optimize_zx.html",
        ctx(request, db, project=project, pages=pages[:80], chosen=chosen,
            gaps=gaps, run=run, nav=nav, nav_tabs=nav_tabs,
            advanced=bool(_get_flag(db, pid, _AF_KEY)),
            notice=notice, saved_n=saved_n, locked_n=locked_n,
            chosen_label=_readable_path(chosen.url) if chosen is not None else "",
            nav_current="issues",
            page_title=i18n.t("zx.opt.title", lang)))


@router.post("/projects/{pid}/optimize")
def optimize_save(request: Request, pid: int, url: str = Form(""),
                  title: str = Form(""), description: str = Form(""),
                  h1: str = Form(""), content: str = Form(""),
                  db: Session = Depends(get_db)):
    """Content Optimizer editor (item 58): save the owner's own copy as proposals.

    The editor writes nothing to the site. Every field the owner changed becomes
    a proposed change in the same flow that already approves, applies, verifies
    and rolls back, so the write path and its guards stay in one place. The copy
    is the owner's: the form starts from the page's current values and nothing
    is generated here.
    """
    redir = require_user(request)
    if redir:
        return redir
    from urllib.parse import quote
    from app.db.models import Page
    from app.core.changes import engine
    from app.core.changes.fields import FLAG_KEY as _AF_KEY, is_advanced
    from app.core.projsettings import get_flag as _get_flag

    project = owned_project(db, pid, request)
    if not project:
        return RedirectResponse("/", status_code=303)
    run = (db.query(CrawlRun).filter_by(project_id=pid, status="done")
           .order_by(CrawlRun.id.desc()).first())
    page = None
    if run and url:
        page = (db.query(Page).filter_by(crawl_run_id=run.id, url=url).first())
    if page is None:
        return RedirectResponse(f"/projects/{pid}/optimize?notice=no_page",
                                status_code=303)
    locked = not _get_flag(db, pid, _AF_KEY)
    saved = skipped = 0
    for field, new, before in (("title", title, page.title),
                               ("description", description, page.meta_description),
                               ("h1", h1, page.h1),
                               ("content", content, "")):
        new = (new or "").strip()
        if not new or new == (before or "").strip():
            continue
        if is_advanced(field) and locked:
            skipped += 1
            continue
        row = engine.propose(db, pid, "page", page.url, field, before or "", new,
                             i18n.t("zx.opt.edit.reason", lang_of(request)))
        if row:
            saved += 1
    loc = (f"/projects/{pid}/optimize?url={quote(url)}&notice=saved&n={saved}")
    if skipped:
        loc += f"&locked={skipped}"
    return RedirectResponse(loc, status_code=303)


def _dash_scan_at(db, pid: int, lang: str) -> str:
    """When the newest finished scan actually finished.

    A done run with no finish stamp is not a reason to show an older run's
    date as if it were this one's: the screen says «غير معروف» instead
    (parent, 2026-12-10)."""
    r = (db.query(CrawlRun.finished_at).filter_by(project_id=pid, status="done")
         .order_by(CrawlRun.id.desc()).first())
    if r is None:
        return ""
    return _cairo_dt(r[0], lang) if r[0] else i18n.t("time.unknown", lang)


def _cairo_dt(d, lang: str) -> str:
    """Scan time in Cairo time with the zone named, same as the other pages."""
    import datetime as _dt
    from zoneinfo import ZoneInfo
    if d.tzinfo is None:
        d = d.replace(tzinfo=_dt.timezone.utc)
    local = d.astimezone(ZoneInfo("Africa/Cairo"))
    if lang == "ar":
        months = ["يناير", "فبراير", "مارس", "أبريل", "مايو", "يونيو", "يوليو",
                  "أغسطس", "سبتمبر", "أكتوبر", "نوفمبر", "ديسمبر"]
        hour = local.hour % 12 or 12
        return (f"{local.day} {months[local.month - 1]} {local.year}، "
                f"{hour}:{local.minute:02d} {'ص' if local.hour < 12 else 'م'}")
    hour = local.hour % 12 or 12
    return (f"{local.strftime('%B')} {local.day}, {local.year}, "
            f"{hour}:{local.minute:02d} {'AM' if local.hour < 12 else 'PM'}")

@router.get("/projects/{pid}/overview", response_class=HTMLResponse)
def overview(request: Request, pid: int, db: Session = Depends(get_db)):
    """Redesigned overview (design section 1): health, next step, issues, quick wins."""
    redir = require_user(request)
    if redir:
        return redir
    from app.main import templates
    from app.core.audit.base import REGISTRY
    from app.db.models import Opportunity
    _t0 = _time.perf_counter()
    user, project, run, _ = _page_context(db, request, pid,
                                          run_done_only=True)
    if not project:
        return RedirectResponse("/", status_code=303)
    gate = service_gate(request, db, "svc_analytics")
    if gate:
        return gate
    lang = lang_of(request)
    limits = plan_limits(user)
    _t_ctx = _time.perf_counter()
    tech = _technical_summary(db, pid, lang, run=run)
    _t_tech = _time.perf_counter()
    next_step = None
    open_issues = 0
    band, band_class = "ok", ""
    if tech:
        open_issues = sum(tech["by_sev"].values())
        score = tech["score"]
        band = "good" if score >= 90 else "ok" if score >= 70 else "bad"
        band_class = {"good": "good", "ok": "", "bad": "bad"}[band]
        if tech["top"]:
            # top[0] is the most severe group; its check carries the explanation.
            # The (check_id, severity) pairs come from the counts the summary
            # already read - the separate DISTINCT query was one more round
            # trip to a remote database for data we were holding (Fathi,
            # 2026-12-07).
            first = sorted(((cid, sev) for (cid, sev) in tech["groups"]),
                           key=lambda x: (["critical", "high", "medium", "low"].index(x[1])
                                          if x[1] in ("critical", "high", "medium", "low") else 9))[0]
            chk = REGISTRY.get(first[0])
            next_step = {"label": tech["top"][0]["label"], "id": tech["top"][0]["id"],
                         "explain": ((chk.explain_ar if lang == "ar" else chk.explain_en) if chk else "")}
    # One statement for the opportunities and the two counters the page needs,
    # instead of three trips (Fathi, 2026-12-07).
    _tasks_done = (select(func.count(Task.id))
                   .where(Task.project_id == pid, Task.status == "done")
                   .correlate(None).scalar_subquery())
    _running = (select(CrawlRun.id)
                .where(CrawlRun.project_id == pid, CrawlRun.status == "running")
                .order_by(CrawlRun.id.desc()).limit(1)
                .correlate(None).scalar_subquery())
    _rows = (db.query(Opportunity, _tasks_done, _running)
             .filter_by(project_id=pid, status="open", type="near_page_one")
             .order_by(Opportunity.score.desc()).all())
    _t_opps = _time.perf_counter()
    opps = [r[0] for r in _rows]
    qw_rows = [{"target": o.target, "pos": (o.evidence or {}).get("avg_position", "")}
               for o in opps[:3]]
    fixes_done = (_rows[0][1] if _rows else
                  db.query(func.count(Task.id)).filter_by(project_id=pid, status="done").scalar() or 0) or 0
    _running_id = _rows[0][2] if _rows else None
    from app.core.crawler.cap import crawl_cap as _cap_eff
    cap = _cap_eff(db, user, project)
    nav, nav_tabs = _zx_nav(pid)
    pill = None
    if is_free_user(user) and tech:
        pill = i18n.t("zx.plan_pill", lang, n=tech["pages"], cap=cap)
    last_scan = _cairo_dt(run.finished_at, lang) if run and run.finished_at else ""
    # --- chart (impressions + clicks), tasks of the week, live scan progress ---
    rng = request.query_params.get("range", "28")
    rng = rng if rng in ("7", "28", "90") else "28"
    conn = _gsc_connection(db, pid)
    chart = None
    if conn and conn.status == "active":
        from app.core.planner.dashboard import daily_series
        ser = daily_series(db, pid, days=int(rng))
        if ser:
            W, H, pad = 640, 180, 12

            def poly(key):
                vals = [(r[key] or 0) for r in ser]
                mx = max(vals) or 1
                n = len(vals)
                return " ".join(
                    f"{round(pad + (W - 2 * pad) * (i / (n - 1 if n > 1 else 1)), 1)},"
                    f"{round(H - pad - (H - 2 * pad) * v / mx, 1)}"
                    for i, v in enumerate(vals))
            chart = {"w": W, "h": H, "imps": poly("impressions"), "clicks": poly("clicks"),
                     "rows": [{"date": str(r["date"]), "imps": r["impressions"] or 0,
                               "clicks": r["clicks"] or 0} for r in ser],
                     "t_imps": sum(r["impressions"] or 0 for r in ser),
                     "t_clicks": sum(r["clicks"] or 0 for r in ser),
                     "max_imps": max((r["impressions"] or 0) for r in ser),
                     "max_clicks": max((r["clicks"] or 0) for r in ser)}
    tasks = []
    if limits.get("tasks"):
        tk = (db.query(Task).filter_by(project_id=pid, week=iso_week(), status="open")
              .order_by(Task.impact.desc(), Task.effort).limit(5).all())
        for i, tsk in enumerate(tk):
            tasks.append({"id": tsk.id,
                          "title": (tsk.title_ar if lang == "ar" else tsk.title_en) or tsk.title_en or tsk.title_ar,
                          "tier": "high" if i < 2 else "mid" if i < 4 else "low"})
    scanning = None
    if _running_id:
        scanning = db.query(CrawlRun).filter_by(id=_running_id).first()
    # the failed-run card reads the newest run, which is the one already in
    # hand when it is not running (Fathi, 2026-12-07: no extra query)
    failed = (scanning if scanning and scanning.status == "failed"
              else (run if run and run.status == "failed" else None))
    scan_pct = 0
    if scanning:
        scan_pct = max(3, min(100, int(round(100 * (scanning.pages_count or 0) / (cap or 1)))))
    _t_chart = _time.perf_counter()
    _log.getLogger("uvicorn.error").info(
        "overview pid=%s ctx=%.0fms tech=%.0fms opps=%.0fms chart=%.0fms pre=%.0fms",
        pid, (_t_ctx - _t0) * 1000, (_t_tech - _t_ctx) * 1000,
        (_t_opps - _t_tech) * 1000, (_t_chart - _t_opps) * 1000,
        (_time.perf_counter() - _t0) * 1000)
    return templates.TemplateResponse(
        request, "overview.html",
        ctx(request, db, project=project, tech=tech, next_step=next_step,
            chart=chart, rng=rng, connection=conn, tasks=tasks, locked_tasks=not limits.get("tasks"),
            scanning=scanning, failed=failed, scan_pct=scan_pct,
            sync_notice=request.query_params.get("notice", ""),
            open_issues=open_issues, fixes_done=fixes_done, crawl_cap=cap,
            band=band, band_class=band_class, qw_count=len(opps), qw_rows=qw_rows,
            nav=nav, nav_tabs=nav_tabs, nav_current="overview", plan_pill=pill,
            last_scan=last_scan, page_title=i18n.t("zx.ov.title", lang)))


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
    gate = service_gate(request, db, "svc_opportunities")
    if gate:
        return gate
    rows = (db.query(Opportunity).filter_by(project_id=pid, status="open")
            .order_by(Opportunity.score.desc()).all())
    groups = []
    for otype in OPP_TYPES:
        items = [o for o in rows if o.type == otype]
        if items:
            groups.append({"type": otype, "opps": items})
    # Expected-impact tier = rank third of the score (text, not an invented number).
    ranked = sorted(rows, key=lambda o: -(o.score or 0))
    n = len(ranked)
    tier = {}
    for i, o in enumerate(ranked):
        tier[o.id] = "high" if i < (n + 2) // 3 else "mid" if i < (2 * n + 2) // 3 else "low"
    nav, nav_tabs = _zx_nav(pid)
    return templates.TemplateResponse(request, "opportunities.html", ctx(
        request, db, project=project, groups=groups, total=len(rows), tier=tier,
        nav=nav, nav_tabs=nav_tabs, nav_current="opps",
        ranked=ranked,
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
    gate = service_gate(request, db, "svc_opportunities")
    if gate:
        return gate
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
from app.core.crypto import encrypt_secret, decrypt_secret
import json as _json

SERVICES = [
    {"type": "gsc", "name": "Google Search Console", "kind": "oauth"},
    {"type": "ga4", "name": "Google Analytics 4", "kind": "oauth"},
    {"type": "bing", "name": "Bing Webmaster Tools", "kind": "api_key"},
    {"type": "serpapi", "name": "SerpApi (real SERP results)", "kind": "api_key"},
    {"type": "serper", "name": "Serper (real SERP results)", "kind": "api_key"},
    {"type": "yandex", "name": "Yandex Webmaster", "kind": "token"},
    {"type": "wordpress", "name": "WordPress", "kind": "credentials"},
    {"type": "shopify", "name": "Shopify", "kind": "token"},
    {"type": "salla", "name": "Salla", "kind": "token"},
    {"type": "zid", "name": "Zid", "kind": "token"},
    # The four social pixels an owner already has, typed in and read back.
    # No OAuth: these are identifiers, and the check fetches the live page
    # (defect 83, 10 Dec).
    {"type": "social", "name": "Social pixels", "kind": "ids"},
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
    # Strict order (Ahmed, 3 Dec): connections open only after a first scan.
    if not db.query(CrawlRun.id).filter_by(project_id=pid, status="done").first():
        return RedirectResponse(f"/projects/{pid}", status_code=303)
    conns = {c.type: c for c in db.query(Connection).filter_by(project_id=pid).all()}
    # A second gsc row must not decide which page says "connected".
    conns["gsc"] = _gsc_connection(db, pid)
    cards = []
    for s in SERVICES:
        c = conns.get(s["type"])
        card = dict(s)
        card["connected"] = bool(c and c.status == "active")
        card["oauth_ready"] = g.configured() if s["kind"] == "oauth" else True
        if s["type"] == "gsc" and card["connected"]:
            card["sync_attempted_at"] = c.sync_attempted_at
            card["sync_rows"] = c.sync_rows or 0
            card["sync_window_start"] = getattr(c, "sync_window_start", None)
            card["sync_window_end"] = getattr(c, "sync_window_end", None)
            card["sync_error"] = c.sync_error
            # A sync that never ran writes no error anywhere, so silence has to
            # be visible too: the card says «المزامنة متأخرة» instead of showing
            # yesterday's time as if it were current (parent, 2026-12-13).
            import datetime as _dt
            _beat = c.sync_attempted_at
            card["sync_stale"] = bool(
                _beat is None
                or (_dt.datetime.utcnow() - _beat) > _dt.timedelta(hours=STALE_SYNC_HOURS))
            # which Search Console property the sync reads: an empty dashboard
            # is usually a property/account mismatch, not a broken sync
            try:
                _creds = g.read_creds(c.encrypted_credentials)
                card["property"] = _creds.get("property") or ""
                card["account_email"] = _creds.get("email") or ""
                # item 11: auto-fix needs the write scope; the card says which
                # grant the project holds so the user can tell them apart.
                card["can_write"] = g.has_write(_creds.get("scopes") or "")
            except Exception:  # noqa: BLE001 - never break the page over a token
                card["property"] = ""
                card["account_email"] = ""
                card["can_write"] = False
        if s["type"] == "ga4" and card["connected"]:
            try:
                _ga = ga4.read_creds(c.encrypted_credentials)
            except Exception:  # noqa: BLE001 - never break the page over stored creds
                _ga = {}
            card["ga4_account"] = _ga.get("email", "")
        if s["type"] == "bing" and card["connected"]:
            from app.db.models import BingQuery
            last = db.query(func.max(BingQuery.week)).filter(BingQuery.project_id == pid).scalar()
            card["bing_week"] = last
            card["bing_rows"] = ([] if not last else
                                 db.query(BingQuery).filter_by(project_id=pid, week=last)
                                 .order_by(BingQuery.impressions.desc()).limit(20).all())
        if s["type"] in ("serpapi", "serper") and card["connected"]:
            from app.core.serp import budget as _serp_budget
            card["serp_limits"] = _serp_budget.limits(db, pid)
            card["serp_today"] = _serp_budget.used_today(db, pid)
            card["serp_month"] = _serp_budget.used_month(db, pid)
        if s["type"] == "wordpress" and card["connected"]:
            try:
                _wp = _json.loads(decrypt_secret(c.encrypted_credentials) or "{}")
            except Exception:  # noqa: BLE001 - never break the page over stored creds
                _wp = {}
            card["wp_site"] = _wp.get("base_url", "")
            card["wp_user"] = _wp.get("username", "")
            card["wp_connected_as"] = _wp.get("connected_as", "")
        if s["type"] == "social":
            from app.core import tracking as _tr
            _st = _tr.load(db, pid)
            card["social"] = dict(_st["extra"], tiktok=_st["tiktok"])
            card["social_last"] = (_st["last"] or {}).get("extra") or {}
            card["social_saved"] = request.query_params.get("social") == "saved"
        if s["type"] == "shopify" and card["connected"]:
            try:
                _sp = _json.loads(decrypt_secret(c.encrypted_credentials) or "{}")
            except Exception:  # noqa: BLE001 - never break the page over stored creds
                _sp = {}
            card["sp_domain"] = _sp.get("shop_domain", "")
            card["sp_name"] = _sp.get("shop_name", "")
        cards.append(card)
    return templates.TemplateResponse(request, "connections.html",
                                      ctx(request, db, project=project, cards=cards,
                                          page_title=i18n.t("project.connections",
                                                            lang_of(request)),
                                          error=request.query_params.get("err")))


@router.get("/projects/{pid}/gsc/health", response_class=HTMLResponse)
def gsc_health(request: Request, pid: int, db: Session = Depends(get_db)):
    """Item 11: the seven Search Console checks, and what can be fixed from here."""
    redir = require_user(request)
    if redir:
        return redir
    from app.main import templates
    from app.core.gsc import health as health_mod
    from app.db.models import GscFixLog
    project = owned_project(db, pid, request)
    if not project:
        return RedirectResponse("/", status_code=303)
    conn = db.query(Connection).filter_by(project_id=pid, type="gsc",
                                          status="active").first()
    report = {"property": "", "checks": [], "summary": {"total": 0, "ok": 0, "warn": 0,
                                                       "fail": 0, "auto_fixable": []}}
    if conn:
        token = None
        try:
            token = g.valid_access_token(conn)
            db.commit()   # a refreshed token has to survive the request
        except Exception:  # noqa: BLE001 - an expired grant must not blank the page
            token = None
        try:
            report = health_mod.collect(conn, access_token=token)
        except Exception:  # noqa: BLE001 - never break the page over a probe
            _log.warning("gsc health collection failed for project %s", pid)
    logs = (db.query(GscFixLog).filter_by(project_id=pid)
            .order_by(GscFixLog.id.desc()).limit(20).all())
    return templates.TemplateResponse(request, "gsc_health.html",
                                      ctx(request, db, project=project, report=report,
                                          conn=conn, logs=logs,
                                          page_title=i18n.t("gsc.health.title", lang_of(request)),
                                          error=request.query_params.get("err"),
                                          applied=request.query_params.get("applied")))


@router.post("/projects/{pid}/gsc/health/sitemap")
def gsc_health_submit_sitemap(request: Request, pid: int, sitemap_url: str = Form(""),
                              db: Session = Depends(get_db)):
    """The one Search Console write this app can make on its own."""
    if not auth.current_user(request):
        return RedirectResponse("/login", status_code=303)
    project = owned_project(db, pid, request)
    if not project:
        return RedirectResponse("/", status_code=303)
    from app.core.gsc import google as _g
    from app.db.models import GscFixLog
    conn = db.query(Connection).filter_by(project_id=pid, type="gsc",
                                          status="active").first()
    url = (sitemap_url or "").strip()
    if not conn or not url:
        return RedirectResponse(f"/projects/{pid}/gsc/health?err=sitemap_missing", status_code=303)
    creds = _g.read_creds(conn.encrypted_credentials)
    if not _g.has_write(creds.get("scopes")):
        return RedirectResponse(f"/projects/{pid}/gsc/health?err=sitemap_scope", status_code=303)
    before = ""
    try:
        before = ",".join(s.get("path", "") for s in
                          _g.list_sitemaps(_g.valid_access_token(conn), creds.get("property") or ""))
    except Exception:  # noqa: BLE001 - the log still records what we tried
        before = ""
    try:
        res = _g.submit_sitemap(_g.valid_access_token(conn), creds.get("property") or "", url)
        after = ",".join(s.get("path", "") for s in
                         _g.list_sitemaps(_g.valid_access_token(conn), creds.get("property") or ""))
        db.add(GscFixLog(project_id=pid, check="sitemap", action=f"submit {url}",
                         before=before, after=after, status="applied"))
        db.commit()
        return RedirectResponse(f"/projects/{pid}/gsc/health?applied=sitemap", status_code=303)
    except Exception:  # noqa: BLE001 - Google's refusal is the outcome to show
        db.add(GscFixLog(project_id=pid, check="sitemap", action=f"submit {url}",
                         before=before, after="", status="failed"))
        db.commit()
        return RedirectResponse(f"/projects/{pid}/gsc/health?err=sitemap_failed", status_code=303)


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


@router.post("/projects/{pid}/connections/social")
def connections_social_save(request: Request, pid: int, tiktok_id: str = Form(""),
                            meta_id: str = Form(""), snap_id: str = Form(""),
                            x_id: str = Form(""), db: Session = Depends(get_db)):
    """Save the social pixel ids from the connections card.

    Same rules as /tracking: an id that does not match its platform is refused
    rather than stored, and the live page is fetched so the card can say
    whether the pixel is really there. GA4 keeps whatever it already had -
    this form does not own it.
    """
    redir = require_user(request)
    if redir:
        return redir
    project = owned_project(db, pid, request)
    if not project:
        return RedirectResponse("/?notice=not_found", status_code=303)
    tiktok = tracking.normalize_tiktok(tiktok_id)
    if tiktok_id.strip() and not tiktok:
        return RedirectResponse(f"/projects/{pid}/connections?err=bad_tiktok",
                                status_code=303)
    raw = {"meta": meta_id, "snap": snap_id, "x": x_id}
    extra = {n: tracking.NORMALIZERS[n](v) for n, v in raw.items()}
    for n, v in raw.items():
        if v.strip() and not extra[n]:
            return RedirectResponse(f"/projects/{pid}/connections?err=bad_{n}",
                                    status_code=303)
    current = tracking.load(db, pid)
    try:
        kw = {"extra_ids": extra} if any(extra.values()) else {}
        result = tracking.check_site(project.base_url, current["ga4"], tiktok, **kw)
    except Exception as exc:                      # a check never blocks the save
        result = {"checked": False, "error": type(exc).__name__}
    tracking.save(db, pid, current["ga4"], tiktok, result, extra)
    return RedirectResponse(f"/projects/{pid}/connections?social=saved",
                            status_code=303)


@router.post("/projects/{pid}/connections/{stype}")
def save_service_key(request: Request, pid: int, stype: str,
                     api_key: str = Form(""), token: str = Form(""),
                     base_url: str = Form(""), username: str = Form(""),
                     app_password: str = Form(""),
                     shop_domain: str = Form(""), access_token: str = Form(""),
                     zid_partner_token: str = Form(""), zid_manager_token: str = Form(""),
                     db: Session = Depends(get_db)):
    if not auth.current_user(request):
        return RedirectResponse("/login", status_code=303)
    if not owned_project(db, pid, request) or stype not in ("bing", "serpapi", "serper", "yandex", "wordpress", "shopify",
                       "salla", "zid"):
        return RedirectResponse("/", status_code=303)
    if stype == "zid":
        # Zid needs two values: the partner token (Authorization) and the
        # store's manager token (X-Manager-Token). Both are proven with a read
        # of /managers/account/me before anything is stored.
        from app.core.connectors.zid import ZidConnector
        partner, manager = zid_partner_token.strip(), zid_manager_token.strip()
        if not partner or not manager:
            return RedirectResponse(f"/projects/{pid}/connections?err=zid_fields", status_code=303)
        try:
            probe = ZidConnector(partner, manager).test_connection()
        except Exception:  # noqa: BLE001 - a dead API is a form error, not a 500
            return RedirectResponse(f"/projects/{pid}/connections?err=zid", status_code=303)
        if not probe.get("ok"):
            code = "zid_auth" if probe.get("error") == "auth" else "zid"
            return RedirectResponse(f"/projects/{pid}/connections?err={code}", status_code=303)
        conn = (db.query(Connection).filter_by(project_id=pid, type="zid").first()
                or Connection(project_id=pid, type="zid"))
        conn.encrypted_credentials = encrypt_secret(_json.dumps(
            {"partner_token": partner, "manager_token": manager,
             "account": probe.get("account") or ""}))
        conn.status = "active"
        conn.sync_error = None
        db.add(conn)
        db.commit()
        return RedirectResponse(f"/projects/{pid}/connections?connected=zid", status_code=303)
    if stype == "salla":
        # Salla's access token is an OAuth 2.0 bearer token with a two-week
        # life. It is proven with a read of /products before it is stored.
        from app.core.connectors.salla import SallaConnector
        if not token.strip():
            return RedirectResponse(f"/projects/{pid}/connections?err=salla_fields", status_code=303)
        try:
            probe = SallaConnector(token.strip()).test_connection()
        except Exception:  # noqa: BLE001 - a dead API is a form error, not a 500
            return RedirectResponse(f"/projects/{pid}/connections?err=salla", status_code=303)
        if not probe.get("ok"):
            code = "salla_auth" if probe.get("error") == "auth" else "salla"
            return RedirectResponse(f"/projects/{pid}/connections?err={code}", status_code=303)
        conn = (db.query(Connection).filter_by(project_id=pid, type="salla").first()
                or Connection(project_id=pid, type="salla"))
        conn.encrypted_credentials = encrypt_secret(_json.dumps(
            {"access_token": token.strip(), "products": probe.get("products")}))
        conn.status = "active"
        conn.sync_error = None
        db.add(conn)
        db.commit()
        return RedirectResponse(f"/projects/{pid}/connections?connected=salla", status_code=303)
    if stype == "shopify":
        # A custom-app Admin API token, proven with a read of the shop before
        # anything is stored. The free path to a test shop is a Partners
        # development store; nothing here creates one.
        from app.core.connectors.shopify import ShopifyConnector, normalise_domain
        shop = normalise_domain(shop_domain)
        if not shop or not access_token.strip():
            return RedirectResponse(f"/projects/{pid}/connections?err=shopify_fields", status_code=303)
        try:
            probe = ShopifyConnector(shop, access_token.strip()).test_connection()
        except Exception:  # noqa: BLE001 - a dead shop is a form error, not a 500
            return RedirectResponse(f"/projects/{pid}/connections?err=shopify", status_code=303)
        if not probe.get("ok"):
            code = {"auth": "shopify_auth", "shop": "shopify_shop"}.get(
                probe.get("error"), "shopify")
            return RedirectResponse(f"/projects/{pid}/connections?err={code}", status_code=303)
        conn = (db.query(Connection).filter_by(project_id=pid, type="shopify").first()
                or Connection(project_id=pid, type="shopify"))
        conn.encrypted_credentials = encrypt_secret(_json.dumps(
            {"shop_domain": shop, "access_token": access_token.strip(),
             "shop_name": probe.get("shop") or ""}))
        conn.status = "active"
        conn.sync_error = None
        db.add(conn)
        db.commit()
        return RedirectResponse(f"/projects/{pid}/connections?connected=shopify", status_code=303)
    if stype == "wordpress":
        # An application password is the only credential we accept: it is
        # revocable on its own and never the account's real password. We test
        # it against /users/me before storing anything, so a typo cannot leave
        # a connection row that silently fails on the first write.
        from app.core.connectors.wordpress import WordPressConnector
        site = (base_url or "").strip()
        if site and not site.lower().startswith(("http://", "https://")):
            site = "https://" + site
        if not site or not username.strip() or not app_password.strip():
            return RedirectResponse(f"/projects/{pid}/connections?err=wordpress_fields", status_code=303)
        try:
            probe = WordPressConnector(site, username.strip(), app_password.strip()).test_connection()
        except Exception:  # noqa: BLE001 - an unreachable site is a form error, not a 500
            # The message of an httpx failure can carry the request URL; the
            # credentials themselves are never logged, and nothing is stored.
            return RedirectResponse(f"/projects/{pid}/connections?err=wordpress", status_code=303)
        if not probe.get("ok"):
            code = "wordpress_auth" if probe.get("error") == "auth" else "wordpress"
            return RedirectResponse(f"/projects/{pid}/connections?err={code}", status_code=303)
        conn = (db.query(Connection).filter_by(project_id=pid, type="wordpress").first()
                or Connection(project_id=pid, type="wordpress"))
        conn.encrypted_credentials = encrypt_secret(_json.dumps(
            {"base_url": site, "username": username.strip(),
             "app_password": app_password.strip(),
             "connected_as": probe.get("user") or ""}))
        conn.status = "active"
        conn.sync_error = None
        db.add(conn)
        db.commit()
        return RedirectResponse(f"/projects/{pid}/connections?connected=wordpress", status_code=303)
    if stype in ("serpapi", "serper"):
        # Checked with the provider's own test: SerpApi's account endpoint
        # spends no search, Serper's check costs one credit (documented in
        # app/core/serp/serper.py). Either way a wrong key never reaches the
        # project's budget.
        from app.core.serp import provider as _serp_provider
        ok, err = _serp_provider.for_type(stype).test_key(api_key)
        payload = {"api_key": api_key}
    elif stype == "bing":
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
def _bing_key(db, pid: int) -> str | None:
    """The project's decrypted Bing API key, or None when Bing is not linked."""
    from app.core.crypto import decrypt_secret
    conn = db.query(Connection).filter_by(project_id=pid, type="bing",
                                         status="active").first()
    if not conn:
        return None
    try:
        return (_json.loads(decrypt_secret(conn.encrypted_credentials)) or {}).get("api_key")
    except Exception:  # noqa: BLE001 - a broken blob reads as "not linked"
        return None


def _kw_market(db, pid: int) -> str:
    """The market to ask Bing about: the first market on the client profile."""
    from app.db.models import ClientProfile
    prof = db.query(ClientProfile).filter_by(project_id=pid).first()
    markets = (prof.markets or []) if prof else []
    return (markets[0] if markets else "eg")[:8]


def _kw_terms_limit(db, pid: int) -> int:
    """How many terms a pull asks about, from the project settings (default 10)."""
    from app.core import projsettings
    try:
        return int(projsettings.get_value(db, pid, "kw_volume_terms", "10") or 10)
    except (TypeError, ValueError):
        return 10


def _kw_volume_terms(db, pid: int, limit=None):
    """The project's own top queries, and the market to ask Bing about.

    The count comes from the project settings (`kw_volume_terms`, default 10)
    and the market from the client profile — nothing here is hardcoded, so the
    dashboard can change both without a deploy.
    """
    from app.core import projsettings
    from app.db.models import ClientProfile, GscQuery
    if limit is None:
        limit = _kw_terms_limit(db, pid)
    try:
        limit = int(limit)
    except (TypeError, ValueError):
        limit = _kw_terms_limit(db, pid)
    limit = max(1, min(_kw_terms_max(db, pid), limit))
    country = _kw_market(db, pid)
    terms = [r[0] for r in (db.query(GscQuery.query)
                            .filter(GscQuery.project_id == pid)
                            .group_by(GscQuery.query)
                            .order_by(func.sum(GscQuery.impressions).desc())
                            .limit(limit).all())]
    return terms, country


# Bing's own throttle answer, per project, so the page can say why it stopped.
_kw_throttled: dict = {}


def _kw_is_throttle(exc) -> bool:
    text = str(exc)
    return "ThrottleUser" in text or '"ErrorCode":4' in text


def kw_throttle_age(db, pid: int):
    """Seconds since Bing last throttled this project's pull, or None."""
    started = _kw_throttled.get(pid)
    return None if not started else int(_time.time() - started)


def _kw_volume_sync(db, pid: int, key: str, terms: list, country: str,
                    language: str = "ar"):
    """Store Bing's volume for these terms; return (stored, failed).

    A failure is logged and counted so the page can say it happened. It never
    becomes a silent zero, and one bad term never stops the rest.
    """
    import datetime as _dt
    from app.core.connectors import bing
    from app.db.models import KeywordVolume
    stored = failed = 0
    for index, term in enumerate(terms, 1):
        try:
            vol = _kw_volume_one(bing, key, term, country)
        except Exception as exc:  # noqa: BLE001 - one bad term must not stop the rest
            failed += 1
            _log.getLogger("uvicorn.error").warning(
                "kw volume failed pid=%s term=%r err=%s msg=%s",
                pid, term[:80], exc.__class__.__name__, str(exc)[:220])
            if _kw_is_throttle(exc):
                # Bing answers 400 ErrorCode 4 "ThrottleUser" once the key has
                # had enough calls (measured 2026-12-08 after ~12 terms). Keep
                # what we have and stop: hammering it only wastes the window.
                _kw_throttled[pid] = _time.time()
                db.commit()
                break
            continue
        if not vol:
            continue  # no data is not a zero: the cell stays «غير متاح»
        db.query(KeywordVolume).filter_by(project_id=pid, term=term, country=country,
                                         language=language).delete()
        db.add(KeywordVolume(project_id=pid, term=term, country=country,
                             language=language, week=vol["week"],
                             impressions=vol["impressions"], broad=vol["broad"],
                             source=vol["source"], fetched_at=_dt.datetime.utcnow()))
        stored += 1
        # Save as we go: a pull of hundreds of terms must keep what it already
        # got, and a restart mid-pull must not throw the whole run away.
        if index % 25 == 0:
            db.commit()
        _time.sleep(KW_VOLUME_PAUSE_S)
    db.commit()
    return stored, failed


def _kw_volume_one(bing, key: str, term: str, country: str):
    """One term, paced and retried once.

    Bing throttles a burst of GetKeywordStats calls, and a throttled term used
    to count as "no data" and vanish from the run (measured 2026-12-08: 12 of
    489 stored before the rest failed). A retry after a pause is cheaper than
    losing the term.
    """
    last = None
    for attempt in range(2):
        try:
            return bing.latest_volume(bing.fetch_keyword_stats(key, term, country))
        except Exception as exc:  # noqa: BLE001
            last = exc
            # A throttle is not transient within seconds: retrying it only
            # spends the window, so the batch stops instead.
            if _kw_is_throttle(exc):
                raise
            if attempt == 0:
                _time.sleep(KW_VOLUME_RETRY_PAUSE_S)
    raise last


def _kw_suggest_sync(db, pid: int, terms, country: str) -> int:
    """Record Google Autocomplete as a demand signal for each term.

    Keyless and free, so it works on a project with nothing connected. The
    count is stored with its source and fetch time and shown beside the volume,
    never instead of it (parent, 2026-12-08). A term Google does not complete
    is stored as 0, which is an answer, not a missing value.
    """
    from app.db.models import KeywordSignal
    from app.core.connectors import suggest as _suggest
    market = (country or "eg").lower()
    hl = "ar" if market in ("", "eg", "sa", "ae") else "en"
    stored = 0
    for term in terms:
        try:
            got = _suggest.fetch_suggestions(term, hl=hl, gl=market)
        except Exception:  # noqa: BLE001 - a signal must never stop the pull
            continue
        db.query(KeywordSignal).filter_by(project_id=pid, term=term,
                                          source="Google Suggest").delete()
        db.add(KeywordSignal(project_id=pid, term=term, source="Google Suggest",
                             value=len(got), fetched_at=_dt.datetime.utcnow()))
        stored += 1
        if stored % 25 == 0:
            db.commit()
    db.commit()
    return stored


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
    # Keyword Research for this project's own top queries, same key, cached
    # weekly. A failure here must never lose the query sync above.
    try:
        terms, country = _kw_volume_terms(db, pid)
        _kw_volume_sync(db, pid, key, terms, country, "ar")
    except Exception:
        db.rollback()
    return RedirectResponse(f"/projects/{pid}/connections?synced=bing", status_code=303)


@router.post("/projects/{pid}/keywords/volume")
def keywords_volume(request: Request, pid: int, db: Session = Depends(get_db),
                    terms: str = Form("")):
    """Bing Keyword Research for this project's own queries (item 82).

    Terms come from the project's stored Search Console queries, the count from
    the project settings (`kw_volume_terms`, default 10), never a hardcoded
    list. Every stored row keeps its source and its fetch time, so the page can
    say where the number came from and when it was pulled.
    """
    if not auth.current_user(request):
        return RedirectResponse("/login", status_code=303)
    project = owned_project(db, pid, request)
    if not project:
        return RedirectResponse("/", status_code=303)
    key = _bing_key(db, pid)
    if not key:
        return RedirectResponse(f"/projects/{pid}/keywords?vol=no_bing", status_code=303)
    wanted = None
    if (terms or "").strip().isdigit():
        wanted = int(terms.strip())
    terms, country = _kw_volume_terms(db, pid, limit=wanted)
    # Never spend the throttled window on a term that already has its number:
    # a batch that stops on ThrottleUser must make progress on the next click.
    if terms:
        from app.db.models import KeywordVolume as _KV2
        have = {t for (t,) in db.query(_KV2.term).filter(
            _KV2.project_id == pid, _KV2.term.in_(terms)).all()}
        terms = [t for t in terms if t not in have]
    language = (project.default_language or "ar")[:20]
    if len(terms) > KW_VOLUME_INLINE_MAX:
        # One Bing request per term: hundreds of terms would hold the request
        # for minutes on a single free instance, so the big pull runs off the
        # request like the page pull does (parent, 2026-12-08).
        with _kw_page_lock:
            now = _time.time()
            started = _kw_page_pulls.get(pid)
            if started and now - started < KW_PAGE_PULL_COOLDOWN:
                return RedirectResponse(f"/projects/{pid}/keywords?vol=running",
                                        status_code=303)
            _kw_page_pulls[pid] = now

        def job():
            session = SessionLocal()
            try:
                _kw_volume_sync(session, pid, key, terms, country, language)
            except Exception:  # noqa: BLE001 - a pull must never take the app down
                session.rollback()
            try:
                _kw_suggest_sync(session, pid, terms, country)
            except Exception:  # noqa: BLE001
                session.rollback()
            finally:
                session.close()
                with _kw_page_lock:
                    _kw_page_pulls.pop(pid, None)

        threading.Thread(target=job, daemon=True).start()
        return RedirectResponse(f"/projects/{pid}/keywords?vol=queued&voln={len(terms)}",
                                status_code=303)
    stored, failed = _kw_volume_sync(db, pid, key, terms, country, language)
    try:
        _kw_suggest_sync(db, pid, terms, country)
    except Exception:  # noqa: BLE001 - the volume above must survive a signal failure
        db.rollback()
    loc = f"/projects/{pid}/keywords?vol={stored}"
    if failed:
        loc += f"&volfail={failed}"
    return RedirectResponse(loc, status_code=303)


@router.post("/projects/{pid}/keywords/volume/page")
def keywords_volume_page(request: Request, pid: int, db: Session = Depends(get_db),
                         f: str = Form("near"), page: str = Form("1")):
    """Pull Bing volume for the terms on the page the user is looking at.

    The pull above only ever asked about the project's top 10 terms, so a term
    the user could see on screen still read «غير متاح» and the page looked
    broken. This one asks about exactly the rows in front of them, capped by
    `kw_volume_page_max`, and it runs off the request so a slow Bing never
    holds the page.
    """
    if not auth.current_user(request):
        return RedirectResponse("/login", status_code=303)
    project = owned_project(db, pid, request)
    if not project:
        return RedirectResponse("/", status_code=303)
    flt = f if f in ("near", "all") else "near"
    try:
        page_no = int(page)
    except (TypeError, ValueError):
        page_no = 1
    key = _bing_key(db, pid)
    user = auth.current_user_obj(request, db)
    limits = plan_limits(user)
    pg = _kw_page_rows(_kw_rows(db, pid), flt, limits.get("queries"), page_no,
                       _kw_page_size(db, pid))
    loc = f"/projects/{pid}/keywords?f={flt}&page={pg['page']}"
    if not key:
        return RedirectResponse(loc + "&volpage=no_bing", status_code=303)
    terms = [r["query"] for r in pg["rows"]][:_kw_pull_max(db, pid)]
    if not terms:
        return RedirectResponse(loc + "&volpage=empty", status_code=303)
    with _kw_page_lock:
        now = _time.time()
        started = _kw_page_pulls.get(pid)
        if started and now - started < KW_PAGE_PULL_COOLDOWN:
            return RedirectResponse(loc + "&volpage=running", status_code=303)
        _kw_page_pulls[pid] = now
    country = _kw_market(db, pid)
    language = (project.default_language or "ar")[:20]

    def job():
        session = SessionLocal()
        try:
            _kw_volume_sync(session, pid, key, terms, country, language)
        except Exception:  # noqa: BLE001 - the pull must never take the app down
            session.rollback()
        finally:
            session.close()
            with _kw_page_lock:
                _kw_page_pulls.pop(pid, None)

    threading.Thread(target=job, daemon=True).start()
    return RedirectResponse(loc + f"&volpage=queued&voln={len(terms)}", status_code=303)


@router.post("/projects/{pid}/connections/{stype}/disconnect")
def disconnect_webmaster(request: Request, pid: int, stype: str, db: Session = Depends(get_db)):
    if not auth.current_user(request):
        return RedirectResponse("/login", status_code=303)
    if not owned_project(db, pid, request) or stype not in (
            "bing", "serpapi", "serper", "yandex", "wordpress", "shopify",
            "salla", "zid", "ga4"):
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


# ---- Bing AI Performance: manual export import (Microsoft ships no API) ----
BING_AI_MAX_BYTES = 2_000_000
# The headers of the last refused file, per project, so the page can print what
# it actually saw. A page message, not data: it is never stored or exported.
_BING_AI_SEEN: dict = {}
_BING_AI_DATE_FORMATS = ("%Y-%m-%d", "%Y/%m/%d", "%d/%m/%Y", "%m/%d/%Y",
                         "%d-%m-%Y", "%Y-%m-%dT%H:%M:%S")


def _bing_ai_date(cell: str):
    for fmt in _BING_AI_DATE_FORMATS:
        try:
            return dt.datetime.strptime(cell[:19], fmt)
        except ValueError:
            continue
    return None


@router.get("/projects/{pid}/bing-ai", response_class=HTMLResponse)
def bing_ai_page(request: Request, pid: int, db: Session = Depends(get_db)):
    """Bing AI Performance (citations and grounding queries) for this project."""
    redir = require_user(request)
    if redir:
        return redir
    project = owned_project(db, pid, request)
    if not project:
        return RedirectResponse("/?notice=not_found", status_code=303)
    from app.main import templates
    from app.db.models import BingAiDaily
    rows = (db.query(BingAiDaily).filter_by(project_id=project.id)
            .order_by(BingAiDaily.date.desc(), BingAiDaily.citations.desc())
            .limit(100).all())
    seen = _BING_AI_SEEN.get(pid) or {}
    return templates.TemplateResponse(request, "bing_ai.html", ctx(
        request, db, project=project, rows=rows,
        total_citations=sum(r.citations or 0 for r in rows),
        queries_n=len({r.query for r in rows if r.query}),
        seen_headers=seen.get("headers") or [],
        seen_at=seen.get("at"),
        page_title=i18n.t("bai.title", lang_of(request))))


@router.post("/projects/{pid}/bing-ai/import")
async def bing_ai_import(request: Request, pid: int, db: Session = Depends(get_db),
                         file: UploadFile = File(None)):
    """Store a Bing AI Performance export, or refuse it and say what it saw.

    The refusal is the point: the export's headers are undocumented, so a file
    that does not match is answered with the headers it carried instead of a
    silent zero or a guessed mapping."""
    redir = require_user(request)
    if redir:
        return redir
    project = owned_project(db, pid, request)
    if not project:
        return RedirectResponse("/?notice=not_found", status_code=303)
    if file is None:
        return RedirectResponse(f"/projects/{pid}/bing-ai?bai=nofile", status_code=303)
    raw = await file.read(BING_AI_MAX_BYTES + 1)
    if len(raw) > BING_AI_MAX_BYTES:
        return RedirectResponse(f"/projects/{pid}/bing-ai?bai=too_big", status_code=303)
    from app.core.imports import bing_ai_csv
    from app.db.models import BingAiDaily
    try:
        parsed = bing_ai_csv.parse(raw)
    except bing_ai_csv.Unsupported as e:
        _BING_AI_SEEN[pid] = {"headers": (e.headers or [])[:40],
                              "at": dt.datetime.utcnow()}
        return RedirectResponse(f"/projects/{pid}/bing-ai?bai=headers", status_code=303)
    if not parsed.rows:
        return RedirectResponse(f"/projects/{pid}/bing-ai?bai=empty", status_code=303)
    stored = 0
    touched = set()
    for r in parsed.rows:
        d = _bing_ai_date(r.get("date", ""))
        if not d:
            continue
        if d not in touched:
            db.query(BingAiDaily).filter(BingAiDaily.project_id == project.id,
                                         BingAiDaily.date == d).delete()
            touched.add(d)
        db.add(BingAiDaily(project_id=project.id, date=d,
                           query=(r.get("query") or "")[:300],
                           citations=int(r.get("citations") or 0),
                           cited_pages=int(r.get("cited_pages") or 0)))
        stored += 1
    if not stored:
        db.rollback()
        _BING_AI_SEEN[pid] = {"headers": parsed.headers[:40], "at": dt.datetime.utcnow()}
        return RedirectResponse(f"/projects/{pid}/bing-ai?bai=headers", status_code=303)
    db.commit()
    _BING_AI_SEEN.pop(pid, None)
    return RedirectResponse(f"/projects/{pid}/bing-ai?bai={stored}", status_code=303)


# --- SERP results on a budget (defect 82) -----------------------------------
def _serp_link(db, pid: int):
    """(key, provider) for the project's linked SERP provider, else (None, "").

    SerpApi first, because it is the one the project started on; a project
    that switched to Serper keeps its old SerpApi row disconnected.
    """
    from app.core.crypto import decrypt_secret
    for stype in ("serpapi", "serper"):
        conn = db.query(Connection).filter_by(project_id=pid, type=stype,
                                             status="active").first()
        if not conn:
            continue
        try:
            key = (_json.loads(decrypt_secret(conn.encrypted_credentials)) or {}).get("api_key")
        except Exception:  # noqa: BLE001 - a broken blob reads as "not linked"
            key = None
        if key:
            return key, stype
    return None, ""


def _serp_key(db, pid: int) -> str | None:
    """The project's decrypted SERP key, or None when nothing is linked."""
    return _serp_link(db, pid)[0]


def _serp_our_domain(db, pid: int) -> str:
    """The project's own host, read from the pages Search Console reports."""
    from urllib.parse import urlparse
    from app.db.models import GscQuery
    row = (db.query(GscQuery.page)
           .filter(GscQuery.project_id == pid, GscQuery.page != "")
           .order_by(GscQuery.date.desc()).first())
    if not row or not row[0]:
        return ""
    host = (urlparse(row[0]).netloc or "").lower()
    return host[4:] if host.startswith("www.") else host


_SERP_LAST: dict[int, float] = {}
SERP_PULL_COOLDOWN = 300  # seconds


@router.post("/projects/{pid}/serp/daily")
def serp_daily(request: Request, pid: int, db: Session = Depends(get_db)):
    """Spend today's allowance in the background: cache first, then SerpApi.

    The click never waits on the network, and a second click inside the
    cooldown does not start a second run.
    """
    if not auth.current_user(request):
        return RedirectResponse("/login", status_code=303)
    project = owned_project(db, pid, request)
    if not project:
        return RedirectResponse("/", status_code=303)
    key, provider = _serp_link(db, pid)
    if not key:
        return RedirectResponse(f"/projects/{pid}/keywords?serp=nokey", status_code=303)
    with _kw_page_lock:
        now = _time.time()
        started = _SERP_LAST.get(pid)
        if started and now - started < SERP_PULL_COOLDOWN:
            return RedirectResponse(f"/projects/{pid}/keywords?serp=running", status_code=303)
        _SERP_LAST[pid] = now
    country = _kw_market(db, pid)
    language = (project.default_language or "ar")[:20]
    our_domain = _serp_our_domain(db, pid)

    def job():
        from app.core.serp import pull as _pull
        session = SessionLocal()
        try:
            _pull.pull_daily(session, pid, key, country, language,
                             our_domain=our_domain, provider=provider)
        except Exception:  # noqa: BLE001 - a pull must never take the app down
            session.rollback()
        finally:
            session.close()
            with _kw_page_lock:
                _SERP_LAST.pop(pid, None)

    threading.Thread(target=job, daemon=True).start()
    return RedirectResponse(f"/projects/{pid}/keywords?serp=queued", status_code=303)


@router.post("/projects/{pid}/serp/pull")
def serp_pull_one(request: Request, pid: int, kw: str = Form(""),
                  db: Session = Depends(get_db)):
    """One keyword the user asked for. May spend the reserve, never the month."""
    if not auth.current_user(request):
        return RedirectResponse("/login", status_code=303)
    project = owned_project(db, pid, request)
    if not project:
        return RedirectResponse("/", status_code=303)
    key, provider = _serp_link(db, pid)
    loc = f"/projects/{pid}/keywords"
    if not key:
        return RedirectResponse(loc + "?serp=nokey", status_code=303)
    if not (kw or "").strip():
        return RedirectResponse(loc + "?serp=empty", status_code=303)
    from app.core.serp import pull as _pull
    res = _pull.pull_one(db, pid, key, kw.strip(), country=_kw_market(db, pid),
                         language=(project.default_language or "ar")[:20],
                         our_domain=_serp_our_domain(db, pid), manual=True,
                         provider=provider)
    status = res["status"] if res["status"] != "blocked" else "blocked_" + res.get("reason", "")
    if res["status"] == "failed":
        status = "failed_" + res.get("reason", "other")
    return RedirectResponse(loc + f"?serp={status}", status_code=303)

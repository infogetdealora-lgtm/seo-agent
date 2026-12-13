from pathlib import Path
import mimetypes as _mimetypes
_mimetypes.add_type("image/webp", ".webp")  # minimal Linux images lack it: served octet-stream otherwise
from fastapi import FastAPI, Request
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from app.db.session import Base, engine
from app.db import models  # noqa: F401 (register tables)
from app.web.routes import router
from app.web.routes_gsc import router as gsc_router
from app.web.routes_ai import router as ai_router
from app.web.routes_client import router as client_router
from app.web.routes_probe_fixture import router as probe_fixture_router
from app.web.routes_codes import router as codes_router
from app.web.routes_changes import router as changes_router
from app.web.routes_tracking import router as tracking_router
from app.web.routes_internal import router as internal_router
from app.web.routes_ga4 import router as ga4_router
from app.web.routes_notify import router as notify_router
from app.web.routes_rankings import router as rankings_router
from app.web.routes_account import router as account_router
from app.web.routes_admin import router as admin_router
from app.web.routes_llms import router as llms_router
from app.web.routes_aeo import router as aeo_router
from app.web.routes_rem import router as rem_router
from app.web.routes_kb import router as kb_router
from app.web.routes_chat import router as chat_router

import logging as _logging
for _n in ("httpx", "httpcore"):
    _logging.getLogger(_n).setLevel(_logging.WARNING)  # request URLs can carry API keys

# Our own INFO lines (the measured "ai stream ..." line, the audit budget lines)
# were being dropped: nothing configured the root logger, so it stayed at
# WARNING and INFO never reached the host's log screen (live, 2026-12-05).
_zuhoor_log = _logging.getLogger("zuhoor")
if not _zuhoor_log.handlers:
    _zh = _logging.StreamHandler()
    _zh.setFormatter(_logging.Formatter("%(levelname)s %(name)s %(message)s"))
    _zuhoor_log.addHandler(_zh)
_zuhoor_log.setLevel(_logging.INFO)

# The crawler's own module loggers are named app.core.crawler.* — not under
# "zuhoor" — so nothing ever printed them and a scan stuck at 0 of 6 pages left
# no trace on the host's log screen (measured 2026-12-10: run 63 and run 64
# both sat at 0 of 6 with a live lease and the worker log showed only uvicorn
# access lines). Same handler, one level up the tree.
_app_log = _logging.getLogger("app")
if not _app_log.handlers:
    _ah = _logging.StreamHandler()
    _ah.setFormatter(_logging.Formatter("%(levelname)s %(name)s %(message)s"))
    _app_log.addHandler(_ah)
_app_log.setLevel(_logging.INFO)
Base.metadata.create_all(bind=engine)


def _migrate_accounts():
    """Additive migration: projects.user_id column + admin seed."""
    from sqlalchemy import text, inspect
    from app.db.session import SessionLocal
    from app.web import auth
    insp = inspect(engine)
    if "user_id" not in [c["name"] for c in insp.get_columns("projects")]:
        with engine.begin() as conn:
            conn.execute(text("ALTER TABLE projects ADD COLUMN user_id INTEGER"))
    if "bot_token" not in [c["name"] for c in insp.get_columns("projects")]:
        with engine.begin() as conn:
            conn.execute(text("ALTER TABLE projects ADD COLUMN bot_token VARCHAR(40)"))
    if "blocked_bots" not in [c["name"] for c in insp.get_columns("projects")]:
        with engine.begin() as conn:
            conn.execute(text("ALTER TABLE projects ADD COLUMN blocked_bots JSON"))
    if "connections" in insp.get_table_names():
        ccols = [c["name"] for c in insp.get_columns("connections")]
        if "sync_window_start" not in ccols:
            with engine.begin() as conn:
                conn.execute(text("ALTER TABLE connections ADD COLUMN sync_window_start DATE"))
        if "sync_window_end" not in ccols:
            with engine.begin() as conn:
                conn.execute(text("ALTER TABLE connections ADD COLUMN sync_window_end DATE"))
    if "last_activity_at" not in [c["name"] for c in insp.get_columns("crawl_runs")]:
        with engine.begin() as conn:
            conn.execute(text("ALTER TABLE crawl_runs ADD COLUMN last_activity_at TIMESTAMP"))
    crcols = [c["name"] for c in insp.get_columns("crawl_runs")]
    if "resume_count" not in crcols:
        with engine.begin() as conn:
            conn.execute(text("ALTER TABLE crawl_runs ADD COLUMN resume_count INTEGER DEFAULT 0"))
    if "frontier" not in crcols:
        with engine.begin() as conn:
            conn.execute(text("ALTER TABLE crawl_runs ADD COLUMN frontier JSON"))
    if "live_checks" not in crcols:
        with engine.begin() as conn:
            conn.execute(text("ALTER TABLE crawl_runs ADD COLUMN live_checks TEXT"))
    if "visual_viewports" not in crcols:
        with engine.begin() as conn:
            conn.execute(text("ALTER TABLE crawl_runs ADD COLUMN visual_viewports VARCHAR(60)"))
    # The worker queue (app/core/crawler/queue.py): additive columns on the
    # run row. Same shape as the rest of this function so an old database and a
    # fresh one end up identical.
    for _col, _ddl in (
            ("queue_cap", "INTEGER DEFAULT 0"),
            ("queued_at", "TIMESTAMP"),
            ("claimed_by", "VARCHAR(80)"),
            ("claimed_at", "TIMESTAMP"),
            ("lease_expires_at", "TIMESTAMP"),
            ("attempts", "INTEGER DEFAULT 0")):
        if _col not in crcols:
            with engine.begin() as conn:
                conn.execute(text(f"ALTER TABLE crawl_runs ADD COLUMN {_col} {_ddl}"))
    if "pagespeed_results" in insp.get_table_names():
        pscols = [c["name"] for c in insp.get_columns("pagespeed_results")]
        for _col, _ddl in (("audits", "JSON"), ("claimed_by", "VARCHAR(80)"),
                           ("claimed_at", "TIMESTAMP")):
            if _col not in pscols:
                with engine.begin() as conn:
                    conn.execute(text(f"ALTER TABLE pagespeed_results ADD COLUMN {_col} {_ddl}"))
    if "ai_visibility" in insp.get_table_names():
        avcols = [c["name"] for c in insp.get_columns("ai_visibility")]
        for _col, _ddl in (("answer", "TEXT"), ("model", "VARCHAR(60)"),
                           ("secs", "FLOAT"), ("run_tag", "VARCHAR(20)")):
            if _col not in avcols:
                with engine.begin() as conn:
                    conn.execute(text(f"ALTER TABLE ai_visibility ADD COLUMN {_col} {_ddl}"))
    if "robots_text" not in crcols:
        with engine.begin() as conn:
            conn.execute(text("ALTER TABLE crawl_runs ADD COLUMN robots_text TEXT"))
    if "sitemap_images" not in crcols:
        with engine.begin() as conn:
            conn.execute(text("ALTER TABLE crawl_runs ADD COLUMN sitemap_images INTEGER DEFAULT 0"))
    # A run that a deploy cut off is interrupted, not failed: 'failed' is for a
    # run that broke, and the card says «جزئي — هيستأنف» for the other one
    # (Ahmed, 2026-12-05). One-time migration over the old rows.
    try:
        with engine.begin() as conn:
            conn.execute(text(
                "UPDATE crawl_runs SET status='failed', error='__interrupted__' "
                "WHERE status='failed' AND error IS NULL AND pages_count > 0"))
    except Exception:
        pass
    if "audit_resume_from" not in crcols:
        with engine.begin() as conn:
            conn.execute(text("ALTER TABLE crawl_runs ADD COLUMN audit_resume_from VARCHAR(60)"))
    # One live scan per project, enforced by the database. Two runs for the
    # same project (a manual click during an auto-resume, or two processes
    # overlapping across a deploy) wrote to the same page and issue rows and
    # the status flipped between them (Fathi, 2026-12-05).
    try:
        with engine.begin() as conn:
            conn.execute(text(
                "UPDATE crawl_runs SET status='failed', error='__interrupted__', "
                "finished_at=CURRENT_TIMESTAMP "
                "WHERE status='running' AND id NOT IN ("
                "  SELECT max(id) FROM crawl_runs WHERE status='running' GROUP BY project_id)"))
    except Exception:  # noqa: BLE001
        pass
    try:
        with engine.begin() as conn:
            conn.execute(text(
                "CREATE UNIQUE INDEX IF NOT EXISTS uq_crawl_runs_one_running "
                "ON crawl_runs (project_id) WHERE status = 'running'"))
    except Exception:  # noqa: BLE001 - the app still runs without the index
        pass
    if "audit_skipped" not in crcols:
        with engine.begin() as conn:
            conn.execute(text("ALTER TABLE crawl_runs ADD COLUMN audit_skipped INTEGER DEFAULT 0"))
    pcols = [c["name"] for c in insp.get_columns("pages")]
    if "extras" not in pcols:
        with engine.begin() as conn:
            conn.execute(text("ALTER TABLE pages ADD COLUMN extras JSON"))
    ccols = [c["name"] for c in insp.get_columns("connections")]
    cadds = [("sync_attempted_at", "TIMESTAMP"), ("sync_rows", "INTEGER"),
             ("sync_error", "TEXT")]
    with engine.begin() as conn:
        for name, typ in cadds:
            if name not in ccols:
                conn.execute(text(f"ALTER TABLE connections ADD COLUMN {name} {typ}"))
    ucols = [c["name"] for c in insp.get_columns("users")]
    adds = [("email_confirmed", "BOOLEAN"), ("confirm_token", "VARCHAR(80)"),
            ("reset_token", "VARCHAR(80)"), ("reset_expires", "TIMESTAMP"),
            ("feature_overrides", "JSON"), ("features_locked", "BOOLEAN")]
    with engine.begin() as conn:
        for name, typ in adds:
            if name not in ucols:
                conn.execute(text(f"ALTER TABLE users ADD COLUMN {name} {typ}"))
        conn.execute(text("UPDATE users SET email_confirmed = TRUE WHERE email_confirmed IS NULL"))
        # a super account is confirmed by definition: the seeded admin and any
        # account promoted later never sit on step 1/4
        conn.execute(text("UPDATE users SET email_confirmed = TRUE "
                          "WHERE is_admin = TRUE AND email_confirmed IS NOT TRUE"))
        conn.execute(text("UPDATE users SET features_locked = FALSE "
                          "WHERE features_locked IS NULL"))
    session = SessionLocal()
    import secrets as _sec
    from app.db.models import Project as _P
    for _pr in session.query(_P).filter((_P.bot_token.is_(None)) | (_P.bot_token == "")).all():
        _pr.bot_token = _sec.token_hex(8)
    session.commit()
    try:
        auth.seed_admin(session)
        # no admin account other than the owner survives a boot
        auth.demote_stray_admins(session)
        from app.core import plans as plan_store
        plan_store.ensure_plans(session)
        # every plan row that predates the service map gets its switches here,
        # so a deploy never locks a paying account out of a service
        plan_store.ensure_service_map(session)
        # a paid account whose plan was set before subscriptions existed gets a
        # row here, so switching the limits to the subscription locks nobody out
        from app.core import subscriptions as _subs
        _subs.backfill_from_plan(session)
    finally:
        session.close()

    # The report and the dashboards read these by project/run; without them every
    # page is a sequential scan of the whole table, which is what a remote
    # database turns into tens of seconds (parent, 2026-12-05). Idempotent and
    # additive: CREATE INDEX IF NOT EXISTS never rewrites a row.
    for stmt in (
        "CREATE INDEX IF NOT EXISTS ix_issues_run ON issues (crawl_run_id)",
        "CREATE INDEX IF NOT EXISTS ix_issues_page ON issues (page_id)",
        "CREATE INDEX IF NOT EXISTS ix_pages_run ON pages (crawl_run_id)",
        "CREATE INDEX IF NOT EXISTS ix_gsc_project_date ON gsc_queries (project_id, date)",
        "CREATE INDEX IF NOT EXISTS ix_opps_project_status ON opportunities (project_id, status)",
        "CREATE INDEX IF NOT EXISTS ix_runs_project_status ON crawl_runs (project_id, status)",
    ):
        try:
            with engine.begin() as conn:
                conn.execute(text(stmt))
        except Exception:
            _logging.getLogger(__name__).warning("index skipped: %s", stmt)



_migrate_accounts()

app = FastAPI(title="Zuhoor", docs_url=None, redoc_url=None, openapi_url=None)


@app.middleware("http")
async def features_locked_guard(request, call_next):
    """A locked account (users.features_locked) can sign in and read what it
    already has, but no write/spend action runs — refused on the server, not
    hidden in CSS. Reading routes (GET) stay open on purpose."""
    if request.method == "POST":
        path = request.url.path
        if path.startswith("/projects/") or path.startswith("/api/"):
            try:
                from app.web import auth as _auth
                from app.db.session import SessionLocal as _SL
                from app.db.models import User as _U
                email = _auth.current_user(request)
                if email:
                    _db = _SL()
                    try:
                        _u = _db.query(_U).filter_by(email=email).first()
                        locked = bool(_u and getattr(_u, "features_locked", False))
                    finally:
                        _db.close()
                    if locked:
                        from fastapi.responses import JSONResponse as _JR
                        from app import i18n as _i18n
                        _lang = "ar"
                        try:
                            _lang = "en" if request.cookies.get("sa_lang") == "en" else "ar"
                        except Exception:
                            pass
                        return _JR(status_code=403,
                                   content={"error": "coming_soon",
                                            "message": _i18n.t("lock.coming_soon", _lang)})
            except Exception:  # noqa: BLE001 - a guard must never break the app
                pass
    return await call_next(request)


@app.middleware("http")
async def auth_before_validation(request, call_next):
    """Unauthenticated POSTs to protected areas redirect to login instead of
    failing body validation with a bare 422 (Kareem security review #2)."""
    if request.method == "POST" and request.url.path.startswith(("/projects", "/admin")):
        from app.web import auth
        if not auth.current_user(request):
            from fastapi.responses import RedirectResponse
            return RedirectResponse("/login", status_code=303)
    return await call_next(request)


@app.middleware("http")
async def remember_project(request, call_next):
    """The floating chat answers about the project the person is looking at.
    The project page records that here, on the server. It is only a hint: the
    chat re-checks it against the account on every read, so a stale or forged
    value can never reach another account's project."""
    resp = await call_next(request)
    path = request.url.path
    if request.method == "GET" and path.startswith("/projects/"):
        rest = path[len("/projects/"):]
        pid = rest.split("/", 1)[0]
        if pid.isdigit():
            resp.set_cookie("sa_pid", pid, max_age=30 * 86400,
                            httponly=True, samesite="lax")
    return resp


@app.middleware("http")
async def security_headers(request, call_next):
    resp = await call_next(request)
    resp.headers.setdefault("X-Content-Type-Options", "nosniff")
    resp.headers.setdefault("X-Frame-Options", "SAMEORIGIN")  # same-origin iframes allowed (embedded runner game)
    resp.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    resp.headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
    resp.headers.setdefault("Strict-Transport-Security", "max-age=31536000; includeSubDomains")
    # The GA4 tag on our own pages loads from googletagmanager and reports to
    # google-analytics. Without these hosts the browser blocks the tag, so the
    # measurement never leaves the page (see app/core/site_tags.py).
    resp.headers.setdefault("Content-Security-Policy",
                            "default-src 'self'; "
                            "img-src 'self' data: https://www.google-analytics.com "
                            "https://www.googletagmanager.com; "
                            "style-src 'self' 'unsafe-inline'; "
                            "script-src 'self' 'unsafe-inline' https://www.googletagmanager.com; "
                            "font-src 'self'; "
                            "connect-src 'self' https://www.google-analytics.com "
                            "https://*.google-analytics.com https://*.analytics.google.com "
                            "https://www.googletagmanager.com; "
                            "frame-ancestors 'self'; base-uri 'self'; form-action 'self'")
    return resp




@app.middleware("http")
async def crawl_autotick(request, call_next):
    """Every inbound request is a chance to move a running crawl forward
    (parent, 2026-12-10). The response goes back first; the tick runs in a
    background thread afterwards, so a visitor never waits for it and the
    request itself is the traffic that keeps Render Free awake."""
    resp = await call_next(request)
    try:
        from app.core.crawler.autotick import kick
        kick()
    except Exception:  # noqa: BLE001 - a tick must never break a request
        pass
    return resp


@app.middleware("http")
async def trailing_slash_redirect(request, call_next):
    path = request.url.path
    if request.method == "GET" and path != "/" and path.endswith("/") and not path.startswith("/static"):
        from fastapi.responses import RedirectResponse
        url = path.rstrip("/")
        if request.url.query:
            url += "?" + request.url.query
        return RedirectResponse(url, status_code=301)
    return await call_next(request)


@app.exception_handler(404)
async def not_found(request, exc):
    from app.web.routes import ctx, lang_of
    from app import i18n
    lang = lang_of(request)
    return templates.TemplateResponse(
        request, "404.html",
        ctx(request, page_title=i18n.t("notfound.title", lang)), status_code=404)

templates = Jinja2Templates(directory=str(Path(__file__).parent / "web" / "templates"))

# CSRF (parent, 2026-12-05): session-bound token in every POST form + a server
# check on the way in. Staged: /admin/* and /projects/* enforce today.
from app.web import csrf as _csrf  # noqa: E402
from app.web.csrf_middleware import CSRFMiddleware  # noqa: E402
templates.env.globals["csrf_field"] = _csrf.field_html
from app.core import site_tags as _site_tags  # noqa: E402
templates.env.globals["site_tags_head"] = _site_tags.head_snippet
templates.env.globals["site_tags_body"] = _site_tags.body_snippet
app.add_middleware(CSRFMiddleware)

import re as _re  # noqa: E402
_LAST_PID_PATH = _re.compile(r"^/projects/(\d+)(?:/|$)")


@app.middleware("http")
async def _remember_last_project(request, call_next):
    """Keep the project the person last opened, so «المساعد الذكي» returns to it.

    /chat opened the newest project instead of the one being worked on
    (parent, 8 December). The cookie holds an id only; /chat uses it only
    when the signed-in account owns that project.
    """
    response = await call_next(request)
    m = _LAST_PID_PATH.match(request.url.path)
    if m:
        response.set_cookie("sa_last_pid", m.group(1), max_age=30 * 24 * 3600,
                            httponly=True, samesite="lax", path="/")
    return response
import json as _json
templates.env.filters.setdefault("tojson", lambda v, indent=None: _json.dumps(v, ensure_ascii=False, indent=indent, default=str))
# Readable (non-ASCII-escaped) JSON for <pre> blocks; autoescape still applies. The built-in
# tojson stays untouched because it is the HTML-safe one used inside <script>.
templates.env.filters["pretty_json"] = lambda v, indent=2: _json.dumps(v, ensure_ascii=False, indent=indent, default=str)
# A change row's entity id can be a full URL or a data: URI; the page shows a
# short label instead of a chip that widens the layout on a phone.
from app.core.changes.display import (  # noqa: E402
    short_entity as _short_entity, entity_title as _entity_title,
    chip_label as _chip_label, value_text as _value_text)
templates.env.filters["short_entity"] = _short_entity
templates.env.filters["entity_title"] = _entity_title
templates.env.filters["chip_label"] = _chip_label
templates.env.filters["value_text"] = _value_text
class _CachedStatic(StaticFiles):
    """Static assets: public, 1 year, immutable. Every asset URL carries
    ?v=<commit> (asset_v), so a deploy invalidates them without a short cache."""
    async def get_response(self, path, scope):
        resp = await super().get_response(path, scope)
        if resp.status_code == 200:
            resp.headers["Cache-Control"] = "public, max-age=31536000, immutable"
        return resp


app.mount("/static", _CachedStatic(directory=str(Path(__file__).parent / "web" / "static")),
          name="static")
def _signed_in_project_ids(request):
    """The signed-in user's project ids, newest first. Empty when signed out."""
    from app.web import auth
    from app.db.models import Project
    from app.db.session import SessionLocal

    db = SessionLocal()
    try:
        user = auth.current_user_obj(request, db)
        if not user:
            return []
        return [p.id for p in db.query(Project).filter_by(user_id=user.id)
                .order_by(Project.id.desc()).all()]
    finally:
        db.close()


def _legacy_project_page(request, suffix):
    """An old project-less link lands on the same page of the only project.

    /dashboard, /issues and friends used to be top-level pages; the screens
    now live under /projects/<id>/. A bare link carries no project, so it goes
    to the person's newest project - the one they were working on last - and
    only an account with no project at all lands on the projects list. A
    signed-out visitor goes through the login flow with ?next= kept (UX review
    2026-12-06, item 5; parent 2026-12-06: the two-project account was landing
    on the list instead of the dashboard).
    """
    from fastapi.responses import RedirectResponse
    from app.web.routes import require_user

    redir = require_user(request)
    if redir:
        return redir
    pids = _signed_in_project_ids(request)
    if pids:
        return RedirectResponse(f"/projects/{pids[0]}/{suffix}", status_code=303)
    return RedirectResponse("/", status_code=303)


@app.get("/dashboard", include_in_schema=False)
def legacy_dashboard(request: Request):
    return _legacy_project_page(request, "dashboard")


@app.get("/issues", include_in_schema=False)
def legacy_issues(request: Request):
    return _legacy_project_page(request, "issues")


@app.get("/account", include_in_schema=False)
def legacy_account(request: Request):
    """The account screen moved to /settings/account."""
    from fastapi.responses import RedirectResponse
    from app.web.routes import require_user

    redir = require_user(request)
    if redir:
        return redir
    return RedirectResponse("/settings/account", status_code=303)


@app.get("/quiz", include_in_schema=False)
def quiz_page():
    """The standalone SEO quiz: no scan, no project, no login."""
    from fastapi.responses import FileResponse
    # Noindex until the page has real text and Quiz schema: it is JavaScript
    # only, so a crawler lands on an empty shell — thin content (parent, 2026-12-06).
    return FileResponse(Path(__file__).parent / "web" / "static" / "quiz" / "index.html",
                        media_type="text/html",
                        headers={"X-Robots-Tag": "noindex, follow"})

# The SEO quiz stands on its own: no scan, no project, no login. It fetches
# bank.generated.json with a relative path, so it has to be served from the
# same origin as its own files — a file:// open breaks the fetch. Mounted as a
# directory with html=True so /quiz/ resolves to index.html.
app.mount("/quiz", _CachedStatic(directory=str(Path(__file__).parent / "web" / "static" / "quiz"),
                                 html=True), name="quiz")
app.include_router(router)
app.include_router(gsc_router)
app.include_router(client_router)
app.include_router(ai_router)
app.include_router(codes_router)
app.include_router(changes_router)
app.include_router(tracking_router)
app.include_router(internal_router)  # POST /internal/crawl-tick (token in WORKER_SECRET)
app.include_router(ga4_router)  # GA4 reports: read the stored read-only grant
app.include_router(notify_router)  # report email: preview then send
app.include_router(rankings_router)
app.include_router(account_router)
app.include_router(admin_router)
app.include_router(llms_router)
app.include_router(aeo_router)
app.include_router(rem_router)  # competitor teardown: REM evidence, no AI
app.include_router(kb_router)  # knowledge base: POST /kb/ask, GET /kb/stats
app.include_router(chat_router)  # floating assistant: /chat/context, /chat/send
from app.web.routes_seo import router as seo_router  # page inspector (ج-16)
from app.web.routes_tools import router as tools_router
from app.web.routes_speed import router as speed_router  # free image compression (و-36)
app.include_router(seo_router)
app.include_router(tools_router)
app.include_router(speed_router)  # speed and performance: /projects/{pid}/speed
app.include_router(probe_fixture_router)  # Kareem link-check probe fixture (test-only, noindex)


@app.on_event("startup")
def start_daily_sync():
    """Daily 06:00 sync of every active GSC connection (Phase 2)."""
    from apscheduler.schedulers.background import BackgroundScheduler

    def sync_all():
        from app.db.session import SessionLocal
        from app.db.models import Connection
        from app.core.gsc.sync import attempt_sync
        from app.core.opportunities.finders import collect
        from app.core.planner.weekly import generate_weekly_tasks
        from app.db.models import Project
        session = SessionLocal()
        try:
            for conn in session.query(Connection).filter_by(type="gsc", status="active"):
                project = session.get(Project, conn.project_id)
                if not project:
                    continue
                try:
                    # attempt_sync, not sync_project: it stamps sync_attempted_at
                    # and sync_error on the connection, so the card shows when
                    # the daily run happened and why it failed. The old call
                    # synced the data and recorded nothing, so a failing 06:00
                    # run looked exactly like a healthy one (parent, 2026-12-13:
                    # the window had moved to 2026-12-12 while the card still
                    # said «آخر مزامنة 2026-12-12 04:16»).
                    res = attempt_sync(session, project.id)
                    if not res.get("ok"):
                        _app_log.warning("gsc daily sync failed project=%s: %s",
                                         project.id, res.get("error"))
                    collect(session, project.id)
                    generate_weekly_tasks(session, project.id)
                except Exception as exc:  # noqa: BLE001 - one project must not stop the rest
                    session.rollback()
                    _app_log.warning("gsc daily sync crashed project=%s: %s",
                                     project.id, exc)
        finally:
            session.close()

    sched = BackgroundScheduler()
    sched.add_job(sync_all, "cron", hour=6, minute=0, id="daily-gsc-sync",
                  timezone="Africa/Cairo", replace_existing=True)

    def weekly_crawl_job():
        # Own thread: a full crawl + link probing can take ~1h per project;
        # the scheduler pool must not block the daily GSC sync behind it.
        import threading as _th
        from app.db.session import SessionLocal
        from app.core.crawler.weekly import weekly_crawl_all
        _th.Thread(target=weekly_crawl_all, args=(SessionLocal,), daemon=True).start()

    # Startup sweep: a service start means every previous crawl thread is
    # dead (Render kills the old instance on deploy/restart), so ANY run
    # still "running" is interrupted by definition — mark it immediately
    # (age 0), not after the 3h job-time grace (Kareem, 2026-12-02). The 3h
    # threshold stays for the weekly job's own start, where a long live
    # crawl is legitimate.
    from app.db.session import SessionLocal as _SL
    from app.core.crawler.weekly import cleanup_stale_runs as _csr
    from app.core.codes.weekly import cleanup_stale_code_runs as _cscr
    _sess = _SL()
    try:
        # Crawl runs are NOT swept to failed here any more: a restart means the
        # thread died but the scan is still resumable, so the row keeps saying
        # "running" and the auto-resume below relaunches it from the pages
        # already stored (parent, 2026-12-05).
        _cscr(_sess, stale_hours=0)
    finally:
        _sess.close()

    # Auto-resume (parent, 2026-12-05): the sweep above turns every run the
    # deploy killed into failed/__interrupted__. Relaunch those from the pages
    # already stored — a scan at 132/500 used to sit dead until a human
    # clicked resume. 20s delay so the health check and DB settle first.
    def _autoresume_job():
        import threading as _th3
        from app.db.session import SessionLocal as _SLR
        from app.core.crawler.autoresume import resume_interrupted_runs as _rir
        try:
            _rir(_SLR, delay_s=20)
        except Exception:
            pass

    import threading as _threading
    _threading.Thread(target=_autoresume_job, daemon=True).start()

    # Watchdog (Kareem, 2026-12-02): every 1 min, fail runs whose heartbeat
    # (last_activity_at, fallback started_at) went quiet > 2 min — a hung
    # fetch or dead worker can no longer pin a run "running" forever.
    def crawl_watchdog_job():
        from app.db.session import SessionLocal as _SL2
        from app.core.crawler.weekly import fail_stalled_runs as _fsr
        _s = _SL2()
        try:
            _fsr(_s)
        finally:
            _s.close()
        _wake_if_stuck()

    def _wake_if_stuck():
        """No row may wait for a worker nobody called.

        The enqueue sends the wake once. A free worker takes ~34s to answer a
        cold start while that first call gives up at 5s, so the wake can be
        lost and the row then waits for a second click. This runs every minute:
        if anything has been queued for over a minute, call the worker again.
        """
        from app.db.session import SessionLocal as _SLw
        from app.core.crawler import queue as _cq
        from app.core import pagespeed_queue as _pq
        from app.config import get_settings as _gsw
        s = _SLw()
        try:
            ages = [a for a in (_cq.queued_seconds(s), _pq.queued_seconds(s))
                    if a is not None]
            if not ages or max(ages) < 60:
                return
            payload = _pq.key_payload(s) if _pq.queued_seconds(s) is not None else None
            st = _gsw()
            _cq.wake_async(getattr(st, "worker_url", "") or "",
                           getattr(st, "worker_secret", "") or "", payload)
            print("WATCHDOG wake: oldest queued %ss" % max(ages), flush=True)
        except Exception as e:  # noqa: BLE001 - the watchdog must never crash
            log.info("watchdog wake failed: %s", e)
        finally:
            s.close()

    sched.add_job(crawl_watchdog_job, "interval", minutes=1,
                  id="crawl-watchdog", replace_existing=True)

    # Weekly auto-crawl, Thursday 07:00 Cairo: the weekly link-check diff
    # (internal 404 / Arabic-link checks) lands beside the weekly GSC pull.
    sched.add_job(weekly_crawl_job, "cron", day_of_week="thu", hour=7, minute=0,
                  timezone="Africa/Cairo", id="weekly-crawl", replace_existing=True)

    # Weekly published-code audit (parent decision, 2026-12-03): Thursday
    # 07:30 Cairo, half an hour after the weekly crawl, so the two jobs never
    # fight over the dyno. Own thread, same heartbeat + watchdog model.
    def code_audit_job():
        import threading as _th2
        from app.db.session import SessionLocal as _SL3
        from app.core.codes.weekly import weekly_code_audit_all
        _th2.Thread(target=weekly_code_audit_all, args=(_SL3,), daemon=True).start()

    sched.add_job(code_audit_job, "cron", day_of_week="thu", hour=7, minute=30,
                  timezone="Africa/Cairo", id="weekly-code-audit",
                  replace_existing=True)

    def code_audit_watchdog_job():
        from app.db.session import SessionLocal as _SL4
        from app.core.codes.weekly import fail_stalled_code_runs as _fscr
        _s4 = _SL4()
        try:
            _fscr(_s4)
        finally:
            _s4.close()

    sched.add_job(code_audit_watchdog_job, "interval", minutes=1,
                  id="code-audit-watchdog", replace_existing=True)

    # Subscription expiry (parent, 2026-12-05): close the periods that ran out,
    # drop the account to free limits and write the audit line. Reads nothing
    # when nothing is due, and never blocks a request: its own job on the same
    # scheduler the other jobs already use.
    def subscription_expiry_job():
        from app.db.session import SessionLocal as _SL6
        from app.core.subscriptions import expire_due as _expire
        _s6 = _SL6()
        try:
            closed = _expire(_s6)
            if closed:
                _logging.getLogger(__name__).info(
                    "subscriptions expired: %s", len(closed))
        except Exception:  # noqa: BLE001 - the next run picks it up
            _s6.rollback()
        finally:
            _s6.close()

    sched.add_job(subscription_expiry_job, "interval", minutes=15,
                  id="subscription-expiry", replace_existing=True)

    # Render Free sleeps the web instance, so a cron inside the process can miss
    # 06:00 entirely: the first start after a nap catches the missed sync up.
    # Idempotent (it only runs for connections older than 20 hours) and guarded
    # by a process-wide lock so two starts do not sync twice (Ahmed, 10 Dec).
    def catch_up_sync():
        from app.core.gsc.conn import CATCHUP_LOCK, stale_project_ids
        from app.core.gsc.sync import attempt_sync
        from app.db.session import SessionLocal as _SyncSession
        if not CATCHUP_LOCK.acquire(blocking=False):
            return
        try:
            session = _SyncSession()
            try:
                for pid in stale_project_ids(session):
                    try:
                        attempt_sync(session, pid)
                    except Exception:  # noqa: BLE001 - the next start retries
                        session.rollback()
            finally:
                session.close()
        finally:
            CATCHUP_LOCK.release()

    import threading as _threading
    _threading.Thread(target=catch_up_sync, name="gsc-catchup", daemon=True).start()
    # A 06:00 cron inside a free instance is missed whenever the instance is
    # asleep at 06:00, and the startup catch-up only runs on a restart — with
    # the keep-alive pings the instance can stay up for days and never restart.
    # Every half hour the same guarded catch-up runs, so a missed morning heals
    # itself within half an hour and the card stops showing a day-old sync
    # (parent, 2026-12-13).
    sched.add_job(catch_up_sync, "interval", minutes=30, id="gsc-catchup",
                  replace_existing=True)
    sched.start()

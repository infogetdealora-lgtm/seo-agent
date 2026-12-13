import datetime as dt
import json
import os
import re
import threading
import time
from urllib.parse import quote
from zoneinfo import ZoneInfo
from fastapi import APIRouter, HTTPException, Request, Depends, Form, Response
from fastapi.responses import (HTMLResponse, RedirectResponse, FileResponse,
                               PlainTextResponse, StreamingResponse)
from sqlalchemy.orm import Session, load_only
from app.db.session import get_db
from app.db.models import (Project, CrawlRun, Issue, Page, FreeScan, PageSpeedResult,
                           Connection, User)
from app.core.countries import COUNTRIES, COUNTRY_CODES, DEFAULT_COUNTRY
from app.core.crawler.crawl import run_crawl
from app.core.crawler.detect import detect_platform
from app.core.audit.runner import run_audit, diff_with_previous
from app.core.errors import safe_error
from app.core.reports.report import build_report, build_client_report, html_to_pdf
from app.config import get_settings
from app import i18n
from . import auth, mailer

router = APIRouter()

CAIRO = ZoneInfo("Africa/Cairo")
PLATFORM_NAMES = {"wordpress": "WordPress", "woocommerce": "WooCommerce",
                  "salla": "Salla", "zid": "Zid", "shopify": "Shopify",
                  "generic": "Custom platform", "auto": "Auto detect"}
# A crawl thread can never legitimately outlive its hard time budget (~8 min)
# plus audit time and margin; older "running" rows are zombies left by a
# server restart (Render kills the thread, the row keeps saying running).
STALE_RUNNING_MINUTES = 13
# How many issue groups get their example URLs looked up. The report renders
# one row per check; past this the list is collapsed behind 'more' anyway.
URL_SAMPLE_GROUPS = 15


_PLATFORM_AR = {"generic": "منصة مخصّصة", "auto": "تلقائي"}


def platform_name(slug: str, lang: str = "ar") -> str:
    key = (slug or "").lower()
    if lang == "ar" and key in _PLATFORM_AR:
        return _PLATFORM_AR[key]
    return PLATFORM_NAMES.get(key, slug or "")


def make_fmt_dt(lang: str):
    def fmt_dt(d) -> str:
        if not d:
            return ""
        if d.tzinfo is None:
            d = d.replace(tzinfo=dt.timezone.utc)
        local = d.astimezone(CAIRO)
        label = i18n.t("time.tz", lang)
        return local.strftime("%Y-%m-%d %H:%M") + f" ({label})"
    return fmt_dt


def lang_of(request: Request) -> str:
    forced = getattr(request.state, "force_lang", None)
    if forced in i18n.SUPPORTED:
        return forced
    lang = request.cookies.get("sa_lang", get_settings().app_default_lang)
    return lang if lang in i18n.SUPPORTED else i18n.DEFAULT



# Cache-busting key for the stylesheets. A returning browser kept the old
# tokens.css and went on drawing 1.37:1 borders after the token itself was
# fixed to 3.07:1 (parent, 2026-12-05). Render exports RENDER_GIT_COMMIT; a
# local run falls back to the process start, so any restart still ships fresh.
_ASSET_V = (os.environ.get("RENDER_GIT_COMMIT") or os.environ.get("GIT_COMMIT")
            or str(int(time.time())))


def asset_v() -> str:
    return _ASSET_V[:12]

def ctx(request: Request, db=None, **kw):
    lang = lang_of(request)
    user_obj = auth.current_user_obj(request, db) if db is not None else None
    tour_seen = False
    if user_obj is not None and db is not None:
        from app.db.models import UserFlag
        tour_seen = (db.query(UserFlag.id)
                     .filter_by(user_id=user_obj.id, key="tour_done").first() is not None)
    base = {"request": request, "lang": lang, "rtl": i18n.is_rtl(lang),
            "asset_v": asset_v(),
            "tour_seen": tour_seen,
            "t": lambda k, **a: i18n.t(k, lang, **a),
            "fmt_dt": make_fmt_dt(lang), "platform_name": (lambda slug, _l=lang: platform_name(slug, _l)),
            "user": (user_obj.email if user_obj else auth.current_user(request)),
            "is_admin": bool(user_obj and user_obj.is_admin),
            "user_plan": (user_obj.plan if user_obj else None),
            "oauth_ready": oauth_ready(),
            "limits": plan_limits(user_obj),
            "is_free": is_free_user(user_obj),
            "page_title": None}
    base.update(kw)
    # every route that renders project.html needs a Search Console state; the
    # default keeps a new route from breaking the connections card.
    base.setdefault("gsc", {"connected": False, "property": "", "email": "", "since": None})
    base["features_locked"] = bool(user_obj and getattr(user_obj, "features_locked", False))
    # last finished scan, shown lightly next to Reports in the mobile More menu
    proj = kw.get("project")
    base["nav_scan_date"] = ""
    if proj is not None and db is not None and getattr(proj, "id", None):
        try:
            from app.db.models import CrawlRun
            r = (db.query(CrawlRun.finished_at).filter_by(project_id=proj.id, status="done")
                 .order_by(CrawlRun.id.desc()).first())
            if r and r[0]:
                base["nav_scan_date"] = _short_date(r[0], lang)
        except Exception:
            base["nav_scan_date"] = ""
    return base


_AR_MONTHS = ["يناير", "فبراير", "مارس", "أبريل", "مايو", "يونيو", "يوليو",
              "أغسطس", "سبتمبر", "أكتوبر", "نوفمبر", "ديسمبر"]
_EN_MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]


def _short_date(d, lang: str) -> str:
    """'3 ديسمبر' / 'Dec 3' in Cairo time."""
    if d.tzinfo is None:
        d = d.replace(tzinfo=dt.timezone.utc)
    local = d.astimezone(CAIRO)
    return (f"{local.day} {_AR_MONTHS[local.month - 1]}" if lang == "ar"
            else f"{_EN_MONTHS[local.month - 1]} {local.day}")


_SLOW = {"t": 0.0, "steps": []}


def _slow(step: str, t0: float) -> None:
    """Record how long one report step took; the route logs the total when it is
    slow, so the next production load says which query hurt (no shell needed)."""
    import time as _time
    dt_ms = (_time.perf_counter() - t0) * 1000
    _SLOW["t"] += dt_ms
    if dt_ms >= 300:
        _SLOW["steps"].append(f"{step}={dt_ms:.0f}ms")


def _slow_report(request: Request, where: str) -> None:
    """Write one row when the report was slow, then reset the counters."""
    total, steps = _SLOW["t"], _SLOW["steps"]
    _SLOW["t"], _SLOW["steps"] = 0.0, []
    if total < 2000:
        return
    try:
        from app.core.debuglog import record_error
        record_error(RuntimeError(f"slow report: total {total:.0f}ms"),
                     where=where, path=str(request.url.path), method="GET",
                     user=str(request.query_params.get("_u", "")),
                     extra="; ".join(steps)[:480])
    except Exception:  # noqa: BLE001 - timing must never break the page
        pass


def safe_next(value: str) -> str:
    """Where to go after signing in: a path on this site, or the home page.

    Only a local path is honoured, so a crafted link cannot bounce someone to
    another host after login."""
    value = (value or "").strip()
    if not value.startswith("/") or value.startswith("//") or "\\" in value:
        return "/"
    if "://" in value or value.startswith("/login"):
        return "/"
    return value[:500]


def require_user(request: Request):
    if not auth.current_user(request):
        # Keep the page the person asked for: opening a report link while
        # signed out used to drop them on the home page after login, which
        # reads as "the report is broken" (parent, 2026-12-05).
        nxt = request.url.path
        if request.url.query:
            nxt += "?" + request.url.query
        return RedirectResponse("/login?next=" + quote(nxt, safe=""), status_code=303)
    return None


def owned_project(db, pid: int, request: Request):
    """The project only if it belongs to the signed-in user; else None."""
    user = auth.current_user_obj(request, db)
    if not user:
        return None
    p = db.get(Project, pid)
    return p if p and p.user_id == user.id else None


def require_admin(request: Request, db):
    """Signed out -> /login; signed in but not an admin -> 403. Never a
    redirect that hides the panel's existence. One implementation, shared with
    every /admin route (app.web.routes_admin)."""
    from app.web.routes_admin import guard
    return guard(request, db)


# Subscriptions: plans live in the DB and are managed from the admin
# dashboard (structure only, no billing yet). plan_limits() applies the plan's
# feature checklist plus any per-subscriber overrides.
from app.core import plans as plan_store


def plan_limits(user) -> dict:
    return plan_store.plan_limits(user)


def is_free_user(user) -> bool:
    return plan_store.is_free_plan(user)


def service_gate(request, db, key: str):
    """403 page when the account's plan does not include this service.

    Refused on the server before a single row is read, so a service the
    account does not pay for never leaks through the page or a JSON route.
    Returns None when the service is on for this account."""
    from app import i18n
    from app.main import templates
    user = auth.current_user_obj(request, db)
    if plan_store.service_enabled(user, key):
        return None
    return templates.TemplateResponse(
        request, "service_locked.html",
        ctx(request, db, page_title=i18n.t("feat.locked_title", lang_of(request))),
        status_code=403)


@router.get("/lang/{lang}")
def set_lang(lang: str, request: Request):
    from urllib.parse import urlsplit
    # Same-site relative path only: never redirect to an external Referer
    # (open-redirect hardening). Anything off-site or odd falls back to "/".
    target = "/"
    ref = request.headers.get("referer") or ""
    sp = urlsplit(ref)
    host = request.headers.get("host", "")
    if ref and sp.netloc == host and sp.path.startswith("/") and not sp.path.startswith("//"):
        target = sp.path + (("?" + sp.query) if sp.query else "")
        # the public landing has one indexable URL per language: / (Arabic) and /en
        if sp.path in ("/", "/en") and not sp.query:
            target = "/en" if lang == "en" else "/"
    resp = RedirectResponse(target, status_code=303)
    if lang in i18n.SUPPORTED:
        resp.set_cookie("sa_lang", lang, max_age=365 * 86400)
    return resp


@router.get("/login", response_class=HTMLResponse)
def login_page(request: Request):
    from app.main import templates
    return templates.TemplateResponse(
        request, "login.html",
        ctx(request, page_title=i18n.t("login.title", lang_of(request)),
            page_desc=i18n.t("login.desc", lang_of(request)),
            next_url=safe_next(request.query_params.get("next", ""))))


@router.post("/login")
def do_login(request: Request, response: Response,
             email: str = Form(...), password: str = Form(...),
             next_url: str = Form(""), db: Session = Depends(get_db)):
    from app.core import authlimit
    from app.core.freescan import client_ip
    em, ip = email.strip().lower(), client_ip(request)
    # strict key = email+IP (a stranger cannot lock the real owner out); wider
    # caps per IP and per email stop spraying and distributed guessing
    pair = f"{em}|{ip}"
    if (authlimit.blocked("login", pair) or authlimit.blocked("loginip", ip, limit=40)
            or authlimit.blocked("loginem", em, limit=50)):
        return RedirectResponse("/login?err=locked", status_code=303)
    user = auth.check_credentials(db, em, password)
    if user:
        user.last_login_at = dt.datetime.utcnow()
        db.commit()
        resp = RedirectResponse(safe_next(next_url), status_code=303)
        auth.login(resp, user.email)
        return resp
    import time as _t
    n_pair = authlimit.record("login", pair)
    authlimit.record("loginip", ip)
    authlimit.record("loginem", em)
    _t.sleep(authlimit.delay_for(n_pair))
    return RedirectResponse("/login?err=1", status_code=303)


@router.get("/logout")
def do_logout(response: Response):
    resp = RedirectResponse("/", status_code=303)
    auth.logout(resp)
    return resp


@router.get("/version")
def version():
    import os
    return {"commit": (os.environ.get("RENDER_GIT_COMMIT") or "unknown")[:8]}


@router.get("/health-detail")
def health_detail():
    """Queue and job health, for a monitor or for us (not the public health).

    /health stays a bare liveness answer that touches nothing: a monitor that
    times out reads as an outage. This one may query the database, so it is a
    separate endpoint that says what the queue is doing: how many scans are
    waiting, how many are running, how many failed in the last day, how long
    the last one took, and when a worker last touched a row.
    """
    from fastapi.responses import JSONResponse
    from app.core.crawler import queue as _cq
    from app.db.session import SessionLocal
    db = SessionLocal()
    try:
        data = _cq.stats(db)
    except Exception as e:  # noqa: BLE001 - a health page must still answer
        return JSONResponse({"ok": False, "error": safe_error(e, "health-detail")},
                            status_code=500)
    finally:
        db.close()
    s = get_settings()
    data.update({"ok": not data.get("job_over_deadline"),
                 "runner": (getattr(s, "crawl_runner", "thread") or "thread"),
                 "worker_url_set": bool(getattr(s, "worker_url", "")),
                 "commit": (os.environ.get("RENDER_GIT_COMMIT") or "unknown")[:8]})
    return JSONResponse(data)


@router.get("/health")
def health():
    """Liveness for external monitors: 200 + the running commit. No DB call,
    no provider call — it must answer even while a crawl is hammering the
    database (a monitor that times out reads as an outage)."""
    import os
    import time
    return {"ok": True, "commit": (os.environ.get("RENDER_GIT_COMMIT") or "unknown")[:8],
            "ts": int(time.time())}


def _whatsapp_number() -> str:
    """The number plan requests go to on WhatsApp, digits only, or "" while no
    number has been given. Never invented and never the internal number: until
    SALES_WHATSAPP is set the button shows as «soon» instead of a link."""
    import os
    return re.sub(r"\D", "", os.environ.get("SALES_WHATSAPP", "") or "")


def _sales_email() -> str:
    """Where a plan request goes. SALES_EMAIL overrides it; the site's own
    mailbox is the default (Ahmed, 2026-12-06: «بالايميل»)."""
    import os
    return os.environ.get("SALES_EMAIL", "") or "info.getdealora@gmail.com"


def _img_facts(plans) -> dict:
    """The image-compression limits landing.html prints.

    One helper for every route that renders the landing page: `/` rendered it
    without these numbers and answered 500 to every visitor who was not signed
    in (2026-12-14, «ظهور شغال؟» — / was a 500, /health a 200).
    """
    from app.core import imaging as _imaging
    from .routes_tools import MAX_UPLOAD as _IMG_MAX_UPLOAD
    _free_cap = next((p["features"].get("img_compress") for p in plans
                      if not p.get("price_cents")), None)
    _paid_cap = next((p["features"].get("img_compress") for p in plans
                      if p.get("price_cents")), None)
    return {"max_mb": _IMG_MAX_UPLOAD // (1024 * 1024),
            "max_width": _imaging.MAX_WIDTH,
            "quality": _imaging.QUALITY,
            "free": _free_cap, "paid": _paid_cap}


@router.get("/landing", response_class=HTMLResponse)
def landing_page(request: Request):
    from app.main import templates
    plans = plan_store.all_plans(active_only=True)
    # The image-compression service is announced with the limits the code
    # actually enforces, read from the same two places that apply them, so the
    # page can never promise a number the tool does not honour (و-36).
    img_facts = _img_facts(plans)
    return templates.TemplateResponse(
        request, "landing.html",
        ctx(request, plans=plans, img_facts=img_facts,
            feature_defs=plan_store.FEATURE_DEFS,
            # the plan buttons ask by email now; landing.html still links to
            # /signup until its owner swaps the href (2026-12-06)
            mail_links=plan_store.plan_mailto_links(
                plans, lang_of(request), _sales_email()),
            wa_number=_whatsapp_number(),
            scan_notice=request.query_params.get("scan_notice")))


def onboarding_steps(db, user, projects):
    """First-run checklist, derived only from THIS account's own data
    (per-account isolation). Returns None once every step is done."""
    from app.db.models import Connection
    ids = [p.id for p in projects]
    scanned = bool(ids) and db.query(CrawlRun.id).filter(
        CrawlRun.project_id.in_(ids), CrawlRun.status == "done").first() is not None
    gsc = bool(ids) and db.query(Connection.id).filter(
        Connection.project_id.in_(ids), Connection.type == "gsc",
        Connection.status == "active").first() is not None
    first = ids[-1] if ids else None  # projects are listed newest-first
    steps = [
        {"key": "confirm", "done": bool(user.email_confirmed or user.is_admin), "href": None},
        {"key": "project", "done": bool(ids), "href": "#add-project"},
        {"key": "scan", "done": scanned, "href": f"/projects/{first}" if first else None},
        {"key": "gsc", "done": gsc, "href": f"/projects/{first}/connections" if first else None},
        {"key": "report", "done": False if not scanned else None,
         "href": f"/projects/{first}/report" if first and scanned else None},
    ]
    # Strict order (Ahmed, 3 Dec): a step opens only after the one before it is
    # done, so the checklist can never show progress that skipped confirmation.
    prev_done = True
    for x in steps:
        x["locked"] = not prev_done
        if x["locked"]:
            x["href"] = None
        prev_done = prev_done and bool(x["done"])
    core = [x for x in steps if x["key"] != "report"]
    if all(x["done"] for x in core):
        return None
    steps = [x for x in steps if x["key"] != "report"]
    n_done = sum(1 for x in steps if x["done"])
    return {"steps": steps, "done": n_done, "total": len(steps),
            "pct": int(100 * n_done / len(steps))}


@router.get("/academy", response_class=HTMLResponse)
def academy_page(request: Request):
    """Item 60: one lesson per official SEO book, built only from the Arabic
    deep summaries in the Drive folder. Every lesson names its source."""
    from app.main import templates
    import pathlib
    data = json.loads((pathlib.Path(__file__).resolve().parents[1] / "data" /
                       "academy_lessons.json").read_text(encoding="utf-8"))
    total = sum(len(x["items"]) for x in data)
    return templates.TemplateResponse(
        request, "academy.html",
        ctx(request, lessons=data, total_items=total))


@router.get("/en/academy", response_class=HTMLResponse)
def academy_page_en(request: Request):
    request.state.force_lang = "en"
    return academy_page(request)


@router.get("/en", response_class=HTMLResponse)
def landing_en(request: Request, db: Session = Depends(get_db)):
    """Indexable English landing (the language is in the URL, not only the
    cookie), paired with / (Arabic) through hreflang."""
    if auth.current_user_obj(request, db):
        return RedirectResponse("/", status_code=303)
    request.state.force_lang = "en"
    return projects_page(request, db)


@router.get("/", response_class=HTMLResponse)
def projects_page(request: Request, db: Session = Depends(get_db)):
    from app.main import templates
    user = auth.current_user_obj(request, db)
    if not user:
        if lang_of(request) == "en" and not getattr(request.state, "force_lang", None):
            return RedirectResponse("/en", status_code=303)
        plans = plan_store.all_plans(active_only=True)
        return templates.TemplateResponse(
            request, "landing.html",
            ctx(request, plans=plans, feature_defs=plan_store.FEATURE_DEFS,
                img_facts=_img_facts(plans),
                mail_links=plan_store.plan_mailto_links(
                    plans, lang_of(request), _sales_email()),
                wa_number=_whatsapp_number(),
                scan_notice=request.query_params.get("scan_notice")))
    projects = (db.query(Project).filter_by(user_id=user.id)
                .order_by(Project.id.desc()).all())
    one_company = plan_store.one_project_only(user) and len(projects) >= 1
    can_add = ((user.email_confirmed or user.is_admin)
               and len(projects) < plan_store.project_cap(user))
    return templates.TemplateResponse(
        request, "projects.html",
        ctx(request, db, projects=projects,
            onboarding=onboarding_steps(db, user, projects),
            notice=request.query_params.get("notice"),
            can_add=can_add, one_company=one_company,
            needs_confirm=not (user.email_confirmed or user.is_admin),
            countries=COUNTRIES, default_country=DEFAULT_COUNTRY,
            page_title=i18n.t("nav.projects", lang_of(request))))


@router.get("/robots.txt")
def robots_txt(request: Request):
    base = str(request.base_url).rstrip("/")
    return PlainTextResponse(
        "User-agent: *\nAllow: /\nDisallow: /projects\nDisallow: /admin\n"
        f"Disallow: /auth\nSitemap: {base}/sitemap.xml\n")


@router.get("/sitemap.xml")
def sitemap_xml(request: Request):
    base = str(request.base_url).rstrip("/")
    alt = (f'<xhtml:link rel="alternate" hreflang="ar" href="{base}/"/>'
           f'<xhtml:link rel="alternate" hreflang="en" href="{base}/en"/>'
           f'<xhtml:link rel="alternate" hreflang="x-default" href="{base}/"/>')
    # A sitemap lists what we want indexed. /login and /signup are app doors,
    # not pages: 78 and 70 words, nothing to rank, and they were two of the
    # five URLs we were handing Google. They stay reachable by link.
    from app.web.page_dates import SITEMAP_PAGES, lastmod
    def _url(path: str, alternates: str = "") -> str:
        stamp = lastmod(path)
        return (f"<url><loc>{base}{path}</loc>"
                + (f"<lastmod>{stamp}</lastmod>" if stamp else "")
                + alternates + "</url>")
    items = _url("/", alt) + _url("/en", alt)
    items += _url("/privacy")
    # A page with no words is not a page we ask Google to index; it enters the
    # sitemap the moment its body lands in the locale files.
    for _slug in CONTENT_SLUGS:
        if (i18n.catalog("ar").get(f"page.{_slug}.body") or "").strip():
            items += _url(f"/{_slug}")
        if (i18n.catalog("en").get(f"page.{_slug}.body") or "").strip():
            items += _url(f"/en/{_slug}")
    return Response(
        content='<?xml version="1.0" encoding="UTF-8"?>'
                '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9" '
                'xmlns:xhtml="http://www.w3.org/1999/xhtml">'
                f"{items}</urlset>",
        media_type="application/xml")


@router.get("/privacy", response_class=HTMLResponse)
def privacy_page(request: Request):
    from app.main import templates
    return templates.TemplateResponse(
        request, "privacy.html",
        ctx(request, page_title=i18n.t("privacy.title", lang_of(request)), page_desc=i18n.t("privacy.desc", lang_of(request))))


# Content pages that do not have words yet (parent, 2026-12-10). The routes
# exist so the words drop straight in; until a page has a body it renders with
# noindex and stays out of the sitemap, so a 404 turns into a page without
# turning into thin content in the index.
CONTENT_SLUGS = ("features", "about", "faq", "terms", "blog")


# /pricing is not a placeholder: the four plans live on the landing page, and
# that page is the one source of truth for them. Measured 2026-12-10: /pricing
# answered 200 with a 3,012-byte placeholder while /landing carried the plans
# (96,494 bytes, 16 plan markers). Git says /pricing never had a route before
# 1faf1c3, so on ba6f8614 the URL was a 404 - there was nothing to restore, and
# a permanent redirect is what puts the plans back on it.
@router.get("/pricing")
def pricing_page():
    return RedirectResponse("/landing", status_code=301)


@router.get("/en/pricing")
def pricing_page_en():
    # There is one landing route, not a per-language one: the page reads the
    # language from the cookie, so /en/pricing lands on the same page.
    return RedirectResponse("/landing", status_code=301)


def _content_page(slug: str, forced_lang: str | None = None):
    def view(request: Request):
        from app.main import templates
        if forced_lang:
            request.state.force_lang = forced_lang
        lang = forced_lang or lang_of(request)
        body = (i18n.catalog(lang).get(f"page.{slug}.body") or "").strip()
        return templates.TemplateResponse(
            request, "content_page.html",
            ctx(request, slug=slug, body=body, ready=bool(body),
                page_title=i18n.t(f"page.{slug}.title", lang),
                page_desc=i18n.t(f"page.{slug}.desc", lang)))
    return view


for _slug in CONTENT_SLUGS:
    router.add_api_route(f"/{_slug}", _content_page(_slug),
                         methods=["GET"], response_class=HTMLResponse)
    router.add_api_route(f"/en/{_slug}", _content_page(_slug, "en"),
                         methods=["GET"], response_class=HTMLResponse)


@router.get("/signup", response_class=HTMLResponse)
def signup_page(request: Request, db: Session = Depends(get_db)):
    if auth.current_user_obj(request, db):
        return RedirectResponse("/", status_code=303)
    from app.main import templates
    # The plan buttons carry ?plan=<key> so the choice survives the signup
    # (parent, 2026-12-05). Unknown keys are ignored, never invented.
    lang = lang_of(request)
    plans = plan_store.all_plans(active_only=True)
    key = (request.query_params.get("plan") or "").strip()
    chosen = next((p for p in plans if p["key"] == key), None)
    # The plan request is an email now, not a WhatsApp message (Ahmed,
    # 2026-12-06: «بالايميل»). The free plan needs no request.
    chosen_mail = ""
    if chosen and chosen["key"] != "free":
        chosen_mail = plan_store.plan_mailto_link(chosen, lang, _sales_email())
    return templates.TemplateResponse(
        request, "signup.html",
        ctx(request, chosen_plan=chosen, chosen_mail=chosen_mail,
            page_title=i18n.t("signup.title", lang), page_desc=i18n.t("signup.desc", lang)))


def _send_code(request: Request, db, email: str, purpose: str):
    """Issue a verification code and 'send' it (SMTP when configured,
    otherwise the dev outbox shows it on the verify page)."""
    code = auth.issue_code(db, email, purpose)
    lang = lang_of(request)
    mailer.send_email(
        email, i18n.t("mail.code_subject", lang),
        i18n.t("mail.code_body", lang, code=code,
               minutes=10))
    return code


_EMAIL_RE = re.compile(
    r"^[A-Za-z0-9!#$%&'*+/=?^_`{|}~.-]+@([A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?\.)+[A-Za-z]{2,}$")


def _valid_email(email: str) -> bool:
    """A plausible address: one @, a local part, a dotted domain, a real TLD.

    Deliberately shape-only: the 6-digit code is what proves the address is
    real, so this only has to reject what cannot be an address at all.
    """
    email = (email or "").strip()
    if not email or len(email) > 320 or " " in email or ".." in email:
        return False
    local, _, domain = email.partition("@")
    if not local or len(local) > 64 or local.startswith(".") or local.endswith("."):
        return False
    return bool(_EMAIL_RE.match(email))


@router.post("/signup")
def do_signup(request: Request, email: str = Form(...),
              db: Session = Depends(get_db)):
    """Free-trial signup: any valid address, then a 6-digit email code.

    It used to accept @gmail.com only (commit 882e6b3, 2026-12-02) with no
    technical reason behind it: the code flow never cared which domain it
    mailed to, and the rule shut out every company that signs up with its own
    address. Any address that looks real is accepted now (parent, 2026-12-08).
    """
    from app.db.models import User
    email = email.strip().lower()
    if not _valid_email(email):
        return RedirectResponse("/signup?err=invalid", status_code=303)
    from app.core import authlimit
    from app.core.freescan import client_ip
    _ip = client_ip(request)
    if (authlimit.blocked("codereq", f"{email}|{_ip}", limit=5) or authlimit.blocked("codereq", email, limit=20)
            or authlimit.blocked("codereq", _ip, limit=20)):
        return RedirectResponse("/signup?err=locked", status_code=303)
    authlimit.record("codereq", f"{email}|{_ip}", email, _ip)
    existing = auth.find_by_email(db, email)
    if existing and existing.email_confirmed:
        return RedirectResponse("/signup?err=exists", status_code=303)
    if not existing:
        auth.create_user(db, email)
    code = _send_code(request, db, email, "signup")
    return _verify_redirect(request, email, "signup", code)


def _verify_redirect(request: Request, email: str, purpose: str, code: str):
    """Redirect to the code entry page. The code itself only travels by email."""
    return RedirectResponse(
        f"/verify?email={quote(email)}&purpose={purpose}", status_code=303)


@router.get("/verify", response_class=HTMLResponse)
def verify_page(request: Request, email: str = "", purpose: str = "signup"):
    from app.main import templates
    if purpose not in ("signup", "login"):
        purpose = "signup"
    return templates.TemplateResponse(
        request, "verify.html",
        ctx(request, email=email, purpose=purpose,
            err=request.query_params.get("err"),
            page_title=i18n.t("verify.title", lang_of(request))))


@router.post("/verify")
def do_verify(request: Request, response: Response, email: str = Form(...),
              code: str = Form(...), purpose: str = Form("signup"),
              db: Session = Depends(get_db)):
    from app.db.models import User
    email = email.strip().lower()
    if purpose not in ("signup", "login"):
        purpose = "signup"
    from app.core import authlimit
    from app.core.freescan import client_ip
    ip = client_ip(request)
    if authlimit.blocked("verify", f"{email}|{ip}", limit=15) or authlimit.blocked("verifyip", ip, limit=60):
        return RedirectResponse(
            f"/verify?email={quote(email)}&purpose={purpose}&err=locked", status_code=303)
    if not auth.verify_code(db, email, purpose, code):
        authlimit.record("verify", f"{email}|{ip}")
        authlimit.record("verifyip", ip)
        return RedirectResponse(
            f"/verify?email={quote(email)}&purpose={purpose}&err=bad",
            status_code=303)
    user = auth.find_by_email(db, email)
    if not user or not user.is_active:
        return RedirectResponse("/login?err=1", status_code=303)
    if not user.email_confirmed:
        user.email_confirmed = True
        user.confirm_token = None
    user.last_login_at = dt.datetime.utcnow()
    db.commit()
    resp = RedirectResponse("/", status_code=303)
    auth.login(resp, email)
    return resp


@router.post("/login/code")
def login_code(request: Request, email: str = Form(...),
               db: Session = Depends(get_db)):
    """Passwordless login: email a 6-digit code to an existing account."""
    from app.db.models import User
    email = email.strip().lower()
    from app.core import authlimit
    from app.core.freescan import client_ip
    ip = client_ip(request)
    if (authlimit.blocked("codereq", f"{email}|{ip}", limit=5) or authlimit.blocked("codereq", email, limit=20)
            or authlimit.blocked("codereq", ip, limit=20)):
        return RedirectResponse("/login?err=locked", status_code=303)
    authlimit.record("codereq", f"{email}|{ip}", email, ip)
    user = auth.find_by_email(db, email)
    if not user or not user.is_active:
        return RedirectResponse("/login?err=1", status_code=303)
    code = _send_code(request, db, email, "login")
    return _verify_redirect(request, email, "login", code)


# ---- Sign in with Google (OAuth, brand Google Cloud app) ----
GOOGLE_AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"
GOOGLE_USERINFO_URL = "https://openidconnect.googleapis.com/v1/userinfo"


def _base_url(request: Request) -> str:
    proto = request.headers.get("x-forwarded-proto", request.url.scheme)
    return f"{proto}://{request.url.netloc}"


def oauth_ready() -> bool:
    import os
    return bool(os.environ.get("GOOGLE_CLIENT_ID")
                and os.environ.get("GOOGLE_CLIENT_SECRET"))


@router.get("/auth/google")
def google_start(request: Request):
    import os
    import secrets as _secrets
    if not oauth_ready():
        return RedirectResponse("/login?err=oauth", status_code=303)
    state = _secrets.token_urlsafe(24)
    redirect_uri = _base_url(request) + "/auth/google/callback"
    params = (f"?client_id={os.environ['GOOGLE_CLIENT_ID']}"
              f"&redirect_uri={quote(redirect_uri, safe='')}"
              f"&response_type=code&scope={quote('openid email profile', safe='')}"
              f"&state={state}&prompt=select_account")
    resp = RedirectResponse(GOOGLE_AUTH_URL + params, status_code=303)
    resp.set_cookie("sa_oauth_state", state, httponly=True, samesite="lax",
                    max_age=600, secure=(request.url.scheme == "https"))
    return resp


@router.get("/auth/google/callback")
def google_callback(request: Request, code: str = "", state: str = "",
                    error: str = "", db: Session = Depends(get_db)):
    import os
    import httpx
    from app.db.models import User
    if error or not code:
        return RedirectResponse("/login?err=oauth", status_code=303)
    if not state or state != request.cookies.get("sa_oauth_state"):
        return RedirectResponse("/login?err=oauth", status_code=303)
    redirect_uri = _base_url(request) + "/auth/google/callback"
    try:
        tok = httpx.post(GOOGLE_TOKEN_URL, data={
            "code": code,
            "client_id": os.environ.get("GOOGLE_CLIENT_ID", ""),
            "client_secret": os.environ.get("GOOGLE_CLIENT_SECRET", ""),
            "redirect_uri": redirect_uri,
            "grant_type": "authorization_code",
        }, timeout=15).json()
        info = httpx.get(GOOGLE_USERINFO_URL, headers={
            "Authorization": f"Bearer {tok.get('access_token', '')}",
        }, timeout=15).json()
    except Exception:
        return RedirectResponse("/login?err=oauth", status_code=303)
    email = (info.get("email") or "").strip().lower()
    if not email or info.get("email_verified") is False:
        return RedirectResponse("/login?err=oauth", status_code=303)
    user = auth.find_by_email(db, email)
    if not user:
        user = auth.create_user(db, email, confirmed=True)
    elif not user.is_active:
        return RedirectResponse("/login?err=1", status_code=303)
    elif not user.email_confirmed:
        user.email_confirmed = True
        user.confirm_token = None
    user.last_login_at = dt.datetime.utcnow()
    db.commit()
    resp = RedirectResponse("/", status_code=303)
    auth.login(resp, email)
    resp.delete_cookie("sa_oauth_state")
    return resp


@router.post("/resend-code")
def resend_code(request: Request, db: Session = Depends(get_db)):
    user = auth.current_user_obj(request, db)
    if user and not user.email_confirmed:
        code = _send_code(request, db, user.email, "signup")
        return _verify_redirect(request, user.email, "signup", code)
    return RedirectResponse("/", status_code=303)


@router.get("/confirm/{token}")
def confirm_email(token: str, db: Session = Depends(get_db)):
    user = db.query(User).filter_by(confirm_token=token).first()
    if user:
        user.email_confirmed = True
        user.confirm_token = None
        db.commit()
        return RedirectResponse("/login?confirmed=1", status_code=303)
    return RedirectResponse("/login?err=1", status_code=303)


@router.get("/resend-confirm")
def resend_confirm(request: Request, db: Session = Depends(get_db)):
    user = auth.current_user_obj(request, db)
    if user and not user.email_confirmed:
        import secrets as _secrets
        user.confirm_token = _secrets.token_urlsafe(24)
        db.commit()
        base = str(request.base_url).rstrip("/")
        lang = lang_of(request)
        mailer.send_email(
            user.email, i18n.t("mail.confirm_subject", lang),
            i18n.t("mail.confirm_body", lang,
                   link=f"{base}/confirm/{user.confirm_token}"))
    return RedirectResponse("/?notice=confirm_sent", status_code=303)


@router.get("/forgot", response_class=HTMLResponse)
def forgot_page(request: Request):
    from app.main import templates
    return templates.TemplateResponse(
        request, "forgot.html",
        ctx(request, page_title=i18n.t("forgot.title", lang_of(request)),
            sent=request.query_params.get("sent")))


@router.post("/forgot")
def do_forgot(request: Request, email: str = Form(...),
              db: Session = Depends(get_db)):
    import secrets as _secrets
    user = auth.find_by_email(db, email)
    if user:
        user.reset_token = _secrets.token_urlsafe(24)
        user.reset_expires = dt.datetime.utcnow() + dt.timedelta(hours=1)
        db.commit()
        base = str(request.base_url).rstrip("/")
        lang = lang_of(request)
        mailer.send_email(
            user.email, i18n.t("mail.reset_subject", lang),
            i18n.t("mail.reset_body", lang, link=f"{base}/reset/{user.reset_token}"))
    return RedirectResponse("/forgot?sent=1", status_code=303)


@router.get("/reset/{token}", response_class=HTMLResponse)
def reset_page(request: Request, token: str, db: Session = Depends(get_db)):
    from app.main import templates
    user = db.query(User).filter_by(reset_token=token).first()
    valid = bool(user and user.reset_expires
                 and user.reset_expires > dt.datetime.utcnow())
    return templates.TemplateResponse(
        request, "reset.html",
        ctx(request, page_title=i18n.t("reset.title", lang_of(request)),
            valid=valid, token=token,
            err=request.query_params.get("err")))


@router.post("/reset/{token}")
def do_reset(request: Request, token: str, password: str = Form(...),
             password2: str = Form(...), db: Session = Depends(get_db)):
    user = db.query(User).filter_by(reset_token=token).first()
    if not (user and user.reset_expires
            and user.reset_expires > dt.datetime.utcnow()):
        return RedirectResponse(f"/reset/{token}", status_code=303)
    if (len(password) < 8 or not any(c.isalpha() for c in password)
            or not any(c.isdigit() for c in password)):
        return RedirectResponse(f"/reset/{token}?err=weak", status_code=303)
    if password != password2:
        return RedirectResponse(f"/reset/{token}?err=mismatch", status_code=303)
    user.password_hash = auth.hash_password(password)
    user.reset_token = None
    user.reset_expires = None
    db.commit()
    return RedirectResponse("/login?reset=1", status_code=303)


@router.post("/scan")
def free_scan_start(request: Request, url: str = Form(...),
                    db: Session = Depends(get_db)):
    from app.core import freescan
    target = freescan.normalize_target(url)
    if not target:
        return RedirectResponse("/?scan_notice=invalid#scan", status_code=303)
    ip = freescan.client_ip(request)
    if freescan.ip_hit_limit(db, ip):
        return RedirectResponse("/?scan_notice=limit#scan", status_code=303)
    scan = freescan.start_scan(db, target, ip)

    def job(scan_id=scan.id):
        from app.db.session import SessionLocal
        session = SessionLocal()
        try:
            freescan.run_scan(session, scan_id)
        finally:
            session.close()

    threading.Thread(target=job, daemon=True).start()
    return RedirectResponse(f"/scan/{scan.token}", status_code=303)


@router.get("/scan/{token}", response_class=HTMLResponse)
def free_scan_page(request: Request, token: str, db: Session = Depends(get_db)):
    from app.main import templates
    from app.core.audit.base import REGISTRY
    from app.core.audit import checks  # noqa: F401
    from app.core.audit.platform_fixes import platform_fix, platform_label
    scan = db.query(FreeScan).filter_by(token=token).first()
    if not scan:
        return RedirectResponse("/#scan", status_code=303)
    lang = lang_of(request)
    sections = []
    if scan.status == "done":
        grouped: dict[str, list] = {}
        for issue in (scan.issues or []):
            grouped.setdefault(issue["check_id"], []).append(issue)
        order = {"critical": 0, "high": 1, "medium": 2, "low": 3, "info": 4}
        for check_id, rows in sorted(grouped.items(),
                                     key=lambda kv: order.get(REGISTRY[kv[0]].severity, 9)
                                     if kv[0] in REGISTRY else 9):
            check = REGISTRY.get(check_id)
            if check:
                sections.append({
                    "title": check.title_ar if lang == "ar" else check.title_en,
                    "explain": check.explain_ar if lang == "ar" else check.explain_en,
                    "fix": check.fix_ar if lang == "ar" else check.fix_en,
                    "platform_fix": platform_fix(check_id, scan.platform or "", lang),
                    "severity": check.severity, "rows": rows})
    return templates.TemplateResponse(
        request, "free_scan.html",
        ctx(request, scan=scan, sections=sections,
            platform_label=platform_label(scan.platform or "", lang),
            page_title="فحص مجاني" if lang == "ar" else "Free scan"))


@router.get("/projects")
def projects_redirect():
    return RedirectResponse("/", status_code=303)


@router.post("/projects")
def create_project(request: Request, db: Session = Depends(get_db),
                   name: str = Form(""), base_url: str = Form(""),
                   platform: str = Form("auto"), language: str = Form("ar"),
                   country: str = Form(DEFAULT_COUNTRY)):
    user = auth.current_user_obj(request, db)
    if not user:
        return RedirectResponse("/login", status_code=303)
    if not user.email_confirmed:
        return RedirectResponse("/?notice=confirm_first", status_code=303)
    from app.core.netguard import url_check
    why = url_check(base_url.strip())
    if why:
        return RedirectResponse(f"/?notice=url_{why}", status_code=303)
    if platform == "auto":
        try:
            platform = detect_platform(base_url)
        except Exception:
            platform = "generic"
    count = db.query(Project).filter_by(user_id=user.id).count()
    if plan_store.one_project_only(user) and count >= 1:
        return RedirectResponse("/?notice=one_company", status_code=303)
    if count >= plan_limits(user)["projects"]:
        return RedirectResponse("/?notice=project_limit", status_code=303)
    import secrets as _sec
    p = Project(name=name, base_url=base_url.rstrip("/"), platform=platform,
                default_language=language,
                country=country if country in COUNTRY_CODES else DEFAULT_COUNTRY,
                user_id=user.id, bot_token=_sec.token_hex(8))
    db.add(p)
    db.commit()
    return RedirectResponse(f"/projects/{p.id}", status_code=303)


@router.get("/projects/{pid}/export/gsc-windows.csv")
def export_gsc_windows(request: Request, pid: int, db: Session = Depends(get_db)):
    """Per-page impressions for two 28-day windows, so a drop can be read.

    The stored rows are per day, so the honest comparison is one window against
    the window before it — not one sync against the last, which the app does
    not snapshot (parent, 2026-12-12).
    """
    redir = require_user(request)
    if redir:
        return redir
    project = owned_project(db, pid, request)
    if not project:
        return RedirectResponse("/", status_code=303)
    from app.db.models import GscQuery
    today = dt.date.today()
    a_start, a_end = today - dt.timedelta(days=28), today - dt.timedelta(days=1)
    b_start, b_end = today - dt.timedelta(days=56), today - dt.timedelta(days=29)
    rows = (db.query(GscQuery.page, GscQuery.date, GscQuery.impressions, GscQuery.clicks)
            .filter(GscQuery.project_id == pid,
                    GscQuery.date >= dt.datetime(b_start.year, b_start.month, b_start.day),
                    GscQuery.date <= dt.datetime(a_end.year, a_end.month, a_end.day)).all())
    agg: dict = {}
    for page, date, imp, clicks in rows:
        d = date.date() if hasattr(date, "date") else date
        win = "last28" if d >= a_start else ("prev28" if d >= b_start else None)
        if win is None:
            continue
        key = (win, page or "")
        cur = agg.get(key, [0, 0])
        agg[key] = [cur[0] + int(imp or 0), cur[1] + int(clicks or 0)]
    import csv as _csv
    import io as _io
    from app.core.csvsafe import safe_row
    buf = _io.StringIO()
    w = _csv.writer(buf)
    w.writerow(["window", "page", "impressions", "clicks"])
    for (win, page), (imp, clicks) in sorted(agg.items()):
        w.writerow(safe_row([win, page, imp, clicks]))
    body = "\ufeff" + buf.getvalue()
    fn = f"gsc-windows-project{project.id}-{a_start}_{a_end}-vs-{b_start}_{b_end}.csv"
    return Response(content=body, media_type="text/csv; charset=utf-8",
                 headers={"Content-Disposition": f'attachment; filename="{fn}"'})


@router.get("/projects/{pid}/export/images.csv")
def export_images_csv(request: Request, pid: int, db: Session = Depends(get_db)):
    """CSV prioritisation list: pages with images missing alt text."""
    redir = require_user(request)
    if redir:
        return redir
    project = owned_project(db, pid, request)
    if not project:
        return RedirectResponse("/", status_code=303)
    run = (db.query(CrawlRun).filter_by(project_id=pid)
           .order_by(CrawlRun.id.desc()).first())
    rows = []
    if run:
        rows = (db.query(Page.url, Page.images_without_alt)
                .filter(Page.crawl_run_id == run.id, Page.images_without_alt > 0)
                .order_by(Page.images_without_alt.desc(), Page.url).all())
    import csv as _csv
    import io as _io
    buf = _io.StringIO()
    w = _csv.writer(buf)
    w.writerow(["page_url", "images_without_alt"])
    from app.core.csvsafe import safe_row
    for url, n in rows:
        w.writerow(safe_row([url, n]))
    body = "\ufeff" + buf.getvalue()
    fn = f"images-without-alt-project{project.id}.csv"
    return Response(body, media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="{fn}"'})


def _issue_detail_text(details: dict) -> str:
    """One human-readable line for an issue's own details (url excluded)."""
    if not details:
        return ""
    parts = []
    for k, v in details.items():
        if k == "url":
            continue
        if isinstance(v, dict):
            v = json.dumps(v, ensure_ascii=False)
        elif isinstance(v, (list, tuple)):
            v = ", ".join(str(x) for x in v)
        parts.append(f"{k}={v}")
    return "; ".join(parts)


def _iter_issue_csv(session, run_id: int, check_id: str):
    """Yield one CSV chunk per issue of one check, streaming (a near-dup
    check can hold tens of thousands of rows on a 512MB instance)."""
    import csv as _csv
    import io as _io

    buf = _io.StringIO()
    _csv.writer(buf).writerow(["page_url", "severity", "check_id",
                               "details", "details_json"])
    yield "\ufeff" + buf.getvalue()
    q = (session.query(Issue.severity, Issue.details, Page.url)
         .outerjoin(Page, Page.id == Issue.page_id)
         .filter(Issue.crawl_run_id == run_id, Issue.check_id == check_id)
         .order_by(Page.url, Issue.id))
    for severity, details, page_url in q.yield_per(1000):
        d = details or {}
        buf = _io.StringIO()
        from app.core.csvsafe import safe_row
        _csv.writer(buf).writerow(safe_row([
            d.get("url") or page_url or "", severity, check_id,
            _issue_detail_text(d),
            json.dumps(d, ensure_ascii=False) if d else "",
        ]))
        yield buf.getvalue()


@router.get("/projects/{pid}/export/issues/{check_id}.csv")
def export_issues_csv(request: Request, pid: int, check_id: str,
                      db: Session = Depends(get_db)):
    """CSV for a single check: every affected page plus the issue's details.

    The report page can only show counts and a sample of URLs per check, so
    this is the full prioritisation list for one check: one row per issue,
    with every key the check recorded in details."""
    redir = require_user(request)
    if redir:
        return redir
    project = owned_project(db, pid, request)
    if not project:
        return RedirectResponse("/", status_code=303)
    run = (db.query(CrawlRun).filter_by(project_id=pid)
           .order_by(CrawlRun.id.desc()).first())
    run_id = run.id if run else None
    safe_check = re.sub(r"[^A-Za-z0-9_.-]", "_", check_id)[:60]
    fn = f"issues-{safe_check}-project{project.id}.csv"

    def rows():
        from app.db.session import SessionLocal
        session = SessionLocal()
        try:
            if run_id is not None:
                yield from _iter_issue_csv(session, run_id, check_id)
            else:
                yield "\ufeffpage_url,severity,check_id,details,details_json\n"
        finally:
            session.close()

    return StreamingResponse(rows(), media_type="text/csv; charset=utf-8",
                             headers={"Content-Disposition":
                                      f'attachment; filename="{fn}"'})


def _fail_stale_run(db: Session, run) -> bool:
    """Close a run whose worker is really gone — never one whose thread is alive.

    This used to key on started_at alone, so any look at a project whose crawl
    began more than 13 minutes ago wrote failed/__interrupted__ over a live
    audit: run 41 finished all 68 checks and still read "failed", its report
    never built, and the screen said an unexpected error stopped the crawl
    (Fathi, 2026-12-05). The heartbeat decides, exactly as the watchdog does:
    a live thread is never failed here, and a dead one is judged by its last
    beat, not by when it began."""
    if run is None or run.status != "running":
        return False
    from app.core.heartbeat import is_live
    if is_live(run.id):
        return False
    last = run.last_activity_at or run.started_at
    if not last:
        return False
    if dt.datetime.utcnow() - last <= dt.timedelta(minutes=STALE_RUNNING_MINUTES):
        return False
    run.status = "failed"
    run.error = "__interrupted__"
    # a run that leaves 'running' carries the moment it stopped: without this
    # the row kept no finish time at all, and every screen that shows "last
    # scan" fell back to an older run's date (parent, 2026-12-10)
    run.finished_at = dt.datetime.utcnow()
    db.commit()
    return True


def _page_context_query(email: str, pid: int, run_done_only: bool = False,
                        with_counts: bool = False):
    """The one statement behind every project screen.

    Kept separate from `_page_context` so a test can compile it and check that
    each subquery is tied to THIS project (Fathi, 2026-12-07, N7).
    """
    from sqlalchemy import func, select
    latest = select(CrawlRun.id).where(CrawlRun.project_id == Project.id)
    if run_done_only:
        latest = latest.where(CrawlRun.status == "done")
    # Correlate the project, not everything: `.correlate(None)` left the
    # subquery with its own `projects` table, so it answered "the newest done
    # run of any project" and every project's screen showed the same crawl
    # (Fathi, 2026-12-07: two projects, identical severity numbers).
    latest = (latest.order_by(CrawlRun.id.desc()).limit(1)
              .correlate(Project).scalar_subquery())
    cols = [User, Project, CrawlRun]
    counts_col = None
    if with_counts:
        # json_agg keeps the counter in the same statement; a backend without
        # it (SQLite in tests) falls back to its own query in the route.
        # Correlated to the run joined above, never to the whole issues table:
        # the same `.correlate(None)` bug made this one count every issue of
        # every run of every project.
        inner = (select(Issue.check_id, Issue.severity,
                        func.count(Issue.id).label("n"))
                 .where(Issue.crawl_run_id == CrawlRun.id)
                 .group_by(Issue.check_id, Issue.severity)
                 .correlate(CrawlRun).subquery())
        counts_col = (select(func.json_agg(func.json_build_object(
                            "check_id", inner.c.check_id,
                            "severity", inner.c.severity,
                            "n", inner.c.n)))
                      .select_from(inner).correlate(None).scalar_subquery())
        cols.append(counts_col)
    return (select(*cols)
            .join(Project, Project.user_id == User.id)
            .outerjoin(CrawlRun, CrawlRun.id == latest)
            .filter(func.lower(User.email) == (email or "").strip().lower(),
                    Project.id == pid))


def _page_context(db: Session, request: Request, pid: int,
                  run_done_only: bool = False, with_counts: bool = False):
    """User + project + latest run (+ issue counts) in ONE round trip.

    The project screens are the heaviest in the app and the database is
    remote, so every separate SELECT is a network round trip: this used to be
    three (user, project, run) before the page did any of its own work, and
    the issue counter was a fourth. Ownership is unchanged - no project
    unless it belongs to the signed-in account - and the user row is kept on
    the request for the rest of it.
    """
    email = auth.current_user(request)
    if not email:
        return None, None, None, None
    _dialect = getattr(getattr(db, "bind", None), "dialect", None)
    # The counter rides along only where the backend can aggregate to JSON in
    # the same statement (Postgres in production; SQLite in tests does not).
    ride_along = (with_counts
                  and getattr(_dialect, "name", "") == "postgresql")
    row = db.execute(_page_context_query(email, pid, run_done_only,
                                         ride_along)).first()
    if not row:
        return None, None, None, None
    user, project, run = row[0], row[1], row[2]
    if not getattr(user, "is_active", True):
        return None, None, None, None
    try:
        request.state.user_obj = user
    except Exception:  # noqa: BLE001 - a bare Request in a test has no state
        pass
    counts = None
    if ride_along:
        raw = row[3] or []
        counts = [(c["check_id"], c["severity"], c["n"]) for c in raw]
    return user, project, run, counts


@router.get("/projects/{pid}", response_class=HTMLResponse)
def project_page(request: Request, pid: int, db: Session = Depends(get_db)):
    import logging as _log
    import time as _time
    _t0 = _time.perf_counter()
    _marks = {}
    redir = require_user(request)
    if redir:
        return redir
    from app.main import templates
    user, project, run, counts = _page_context(db, request, pid,
                                               with_counts=True)
    if not project:
        return RedirectResponse("/?notice=not_found", status_code=303)
    _fail_stale_run(db, run)
    issues = []
    diff = {"new": [], "fixed": [], "new_neardup": 0, "fixed_neardup": 0}
    issues_total = 0
    issue_groups = []
    if run and run.status == "done":
        # OOM fix: never load full Page rows (shingles/extras) for issue
        # display - every issue carries details.url, so Issue columns alone
        # are enough. Counts come from a DB aggregate; display rows are
        # capped per group. (37k near-dup rows on coupon sites OOM'd the
        # 512MB instance when the full join was loaded.)
        from app.core.reports.report import SEVERITY_ORDER
        from sqlalchemy import func
        issues_total = (db.query(func.count(Issue.id))
                        .filter(Issue.crawl_run_id == run.id).scalar()) or 0
        if counts is None:
            counts = (db.query(Issue.check_id, Issue.severity,
                               func.count(Issue.id))
                      .filter(Issue.crawl_run_id == run.id)
                      .group_by(Issue.check_id, Issue.severity).all())
        counts.sort(key=lambda r: (SEVERITY_ORDER.index(r[1])
                                   if r[1] in SEVERITY_ORDER else 99))
        cap = plan_limits(user)["report_issues"]
        diff = diff_with_previous(db, run)
        _marks["diff_ms"] = (_time.perf_counter() - _t0) * 1000
        GROUP_SHOW = 5  # rendered rows per group; the rest open on /issues
        gmap = {}
        for check_id, severity, cnt in counts:
            gmap[check_id] = {"check_id": check_id, "severity": severity,
                              "rows": [], "total": cnt}
        shown = 0
        per_group_counts = {cid: 0 for cid, _, _ in counts}
        # Perf (Fathi, 2026-12-07): the row cap belongs in SQL. Before this,
        # every issue row of the run (details JSON included) was loaded and
        # sorted in Python, then thrown away past the cap - 1,202 rows across
        # 46 groups on project 20. row_number() over the severity rank keeps
        # exactly GROUP_SHOW rows per check_id, ordered the same way.
        from sqlalchemy import case as _case
        sev_rank = {v: i for i, v in enumerate(SEVERITY_ORDER)}
        sev_case = _case(*[(Issue.severity == v, i) for v, i in sev_rank.items()],
                         else_=99)
        ranked = (db.query(
                      Issue.check_id.label("check_id"),
                      Issue.severity.label("severity"),
                      Issue.details.label("details"),
                      func.row_number().over(
                          partition_by=Issue.check_id,
                          order_by=(sev_case, Issue.id)).label("rn"))
                  .filter(Issue.crawl_run_id == run.id).subquery())
        rows = (db.query(ranked.c.check_id, ranked.c.severity, ranked.c.details)
                .filter(ranked.c.rn <= GROUP_SHOW).all())
        class _Iss:  # template expects issue.details / issue.check_id
            __slots__ = ("check_id", "severity", "details")

        def _mk(check_id, severity, details):
            iss = _Iss()
            iss.check_id, iss.severity, iss.details = check_id, severity, details
            return (iss, None)

        # Pass 1: one representative row per group REGARDLESS of the plan cap
        # (Kareem): a "+N more" header never appears with no visible row.
        # Pass 2 spends what is left of the cap, in severity order, on extras.
        taken = set()
        for idx, (check_id, severity, details) in enumerate(rows):
            if per_group_counts[check_id] == 0:
                per_group_counts[check_id] = 1
                shown += 1
                taken.add(idx)
                gmap[check_id]["rows"].append(_mk(check_id, severity, details))
        for idx, (check_id, severity, details) in enumerate(rows):
            if cap and shown >= cap:
                break
            if idx in taken or per_group_counts[check_id] >= GROUP_SHOW:
                continue
            per_group_counts[check_id] += 1
            shown += 1
            gmap[check_id]["rows"].append(_mk(check_id, severity, details))
        issues = [iss for g in gmap.values() for iss in g["rows"]]
        issue_groups = [g for g in gmap.values() if g["rows"] or g["total"]]
        _marks["issues_ms"] = (_time.perf_counter() - _t0) * 1000
    crawl_progress = None
    live = None
    from app.core.crawler.cap import crawl_cap as _cap_eff, time_budget as _budget_eff
    eff_cap = _cap_eff(db, user, project)
    eff_budget = _budget_eff(db, project)
    from app.core import projsettings as _ps
    proj_max_pages = _ps.get_value(db, project.id, "max_pages", "")
    proj_budget = _ps.get_value(db, project.id, "time_budget_s", "")
    env_cap = get_settings().max_crawl_pages
    env_budget = get_settings().crawl_time_budget_s
    if run:
        from app.core import progress as _pg_live
        _snap = _pg_live.snapshot(run.id)
        if _snap and run.status in ("queued", "claimed", "running") \
                and _snap.get("stage") == "done":
            _snap = None   # the previous attempt's checklist, not this one's
        if _snap:
            live = _live_payload(_snap, lang_of(request))
        elif run.status in ("queued", "claimed", "running"):
            live = _pending_payload(lang_of(request)) or None
    if run and run.status == "running" and run.started_at:
        from app.core.crawler.cap import crawl_cap as _cap_for
        cap = _cap_for(db, user, project)
        done = run.pages_count or 0
        elapsed = max(1, int((dt.datetime.utcnow() - run.started_at).total_seconds()))
        rate = done / elapsed if done else 0
        eta_s = int((cap - done) / rate) if rate > 0 and done < cap else None
        lang = lang_of(request)
        from app.core import progress as _pg
        _ph = _pg.get(run.id)
        if _ph:
            eta_text = i18n.t("progress.links", lang, d=_ph["done"], t=_ph["total"])
        elif done >= cap:
            eta_text = i18n.t("progress.analyzing", lang)
        else:
            eta_text = (i18n.t("progress.eta", lang, m=eta_s // 60 + 1)
                        if eta_s is not None else i18n.t("progress.eta_soon", lang))
        elapsed_text = i18n.t("progress.elapsed", lang, m=elapsed // 60,
                              s=f"{elapsed % 60:02d}")
        # A bar that reads "99% · 25/25" while the run is still working is a
        # lie: after the page crawl the polite link-probe pass and the analysis
        # still run, and the page count cannot move any further. Say which
        # phase it is in and show a moving bar instead of a frozen percentage.
        phase = "links" if _ph else ("analyzing" if cap and done >= cap else "crawl")
        _lcd = int((live or {}).get("checks_done") or 0)
        _lct = int((live or {}).get("checks_total") or 0)
        _pct = min(40, round(40 * done / cap)) if cap else 0
        if cap and done >= cap:
            _pct = 40
        if _lcd and _lct:
            _pct = max(_pct, min(60, 40 + round(20 * _lcd / _lct)))
        if _ph:
            _pct = max(_pct, min(99, 60 + round(39 * int(_ph.get("done") or 0)
                                                / max(1, int(_ph.get("total") or 0)))))
        crawl_progress = {"done": done, "cap": cap,
                          "pct": _pct,
                          "phase": phase,
                          "elapsed": elapsed, "eta": eta_s,
                          "eta_text": eta_text, "elapsed_text": elapsed_text}
    from app.core.audit.base import REGISTRY
    lang = lang_of(request)
    issue_titles = {cid: (c.title_ar if lang == "ar" else c.title_en)
                    for cid, c in REGISTRY.items()}
    plans = plan_store.all_plans()
    if user and user.is_admin:
        eff_plan = max(plans, key=lambda p: p["order"], default=None)
    else:
        eff_plan = next((p for p in plans
                         if p["key"] == (getattr(user, "plan", None) or "free")),
                        None)
    plan_name = (eff_plan["name_ar"] if lang == "ar" else eff_plan["name_en"]) \
        if eff_plan else ""
    # Any run that stopped with pages stored can be continued from those pages.
    # Requiring a specific error marker hid the resume button on a run that
    # failed for any other reason, and the person was left with no way back
    # into his own scan (Ahmed, 2026-12-05).
    resumable = (run and run.status in ("failed", "done")
                 and (run.pages_count or 0) > 0)
    # real Search Console state for the connections card on this page
    gsc_state = {"connected": False, "property": "", "email": "", "since": None}
    _conn = db.query(Connection).filter_by(project_id=pid, type="gsc").first()
    if _conn and _conn.status == "active":
        gsc_state["connected"] = True
        gsc_state["since"] = _conn.sync_attempted_at
        try:
            from app.core.gsc import google as _g
            _creds = _g.read_creds(_conn.encrypted_credentials)
            gsc_state["property"] = _creds.get("property") or ""
            gsc_state["email"] = _creds.get("email") or ""
        except Exception:  # noqa: BLE001 - never break the page over a token
            pass
    # How many checks the run actually finished, for an honest closing line:
    # "108 of 110 checks done - the budget stopped the last two" instead of a
    # bare "cut off" next to a bar that says 100% (Ahmed, 2026-12-07).
    checks_done = checks_total = 0
    if run is not None:
        try:
            _blob = run.live_checks
            if isinstance(_blob, str):
                _blob = json.loads(_blob)
            _cs = (_blob or {}).get("checks") or []
            checks_total = len(_cs)
            checks_done = sum(1 for c in _cs if c.get("state") == "done")
        except Exception:  # noqa: BLE001 - a broken blob must not break the page
            checks_done = checks_total = 0
    _marks["pre_render_ms"] = (_time.perf_counter() - _t0) * 1000
    _log.getLogger("uvicorn.error").info(
        "project_page pid=%s run=%s diff=%.0fms issues_block=%.0fms prerender=%.0fms rows=%d groups=%d",
        pid, getattr(run, "id", None), _marks.get("diff_ms", -1),
        _marks.get("issues_ms", -1), _marks.get("pre_render_ms", -1),
        len(issues), len(issue_groups))
    return templates.TemplateResponse(request, "project.html",
                                      ctx(request, db, project=project, run=run, gsc=gsc_state,
                                          resumable=resumable,
                                          issues=issues, diff=diff,
                                          issue_groups=issue_groups,
                                          issues_total=issues_total,
                                          issue_titles=issue_titles,
                                          countries=COUNTRIES,
                                          crawl_progress=crawl_progress,
                                          live=live,
                                          checks_done=checks_done,
                                          checks_total=checks_total,
                                          eff_cap=eff_cap, eff_budget=eff_budget,
                                          proj_max_pages=proj_max_pages, proj_budget=proj_budget,
                                          env_cap=env_cap, env_budget=env_budget,
                                          pagespeed=(db.query(PageSpeedResult)
                                                     .filter_by(project_id=pid)
                                                     .order_by(PageSpeedResult.id.desc())
                                                     .first()),
                                          page_title=project.name,
                                          plan_name=plan_name))


_DEAD_SCAN_AT: dict = {}
# A poll every 1.5s against a remote database costs a round trip each time and
# the answer cannot change faster than the crawl thread writes it. Two seconds
# of memory per project keeps the endpoint off the database for repeat polls
# without ever showing a number older than one poll interval.
_STATUS_CACHE: dict = {}
_STATUS_CACHE_S = 2.0


@router.get("/projects/{pid}/status")
def crawl_status(request: Request, pid: int, db: Session = Depends(get_db)):
    """Lightweight crawl-progress poll for the waiting game (replaces
    refetching the whole project page every 5s, which OOM'd small
    instances on big crawls)."""
    from fastapi.responses import JSONResponse
    email = auth.current_user(request)
    if not email:
        return JSONResponse({"detail": "auth"}, status_code=401)
    # Keyed by project AND account: a cache hit must never answer for a
    # project the caller does not own.
    _ck = (pid, (email or "").strip().lower())
    _hit = _STATUS_CACHE.get(_ck)
    if _hit and time.monotonic() - _hit[0] < _STATUS_CACHE_S:
        return JSONResponse(_hit[1])
    # One round trip for user + project + the run being watched (Fathi,
    # 2026-12-07): this endpoint is polled while a scan runs and used to spend
    # ~800ms on its own queries. The row is the RUNNING one, not the newest id:
    # after a deploy the resume creates a fresh row while the interrupted one
    # still reads failed (Fathi, 2026-12-05).
    from sqlalchemy import func as _f, select as _sel
    # Correlated to the project in the outer query, never uncorrelated: with
    # `.correlate(None)` both answered "the newest run of any project", so the
    # poll showed another project's crawl while this one was running
    # (Fathi, 2026-12-07, same cause as N7).
    _latest_any = (_sel(CrawlRun.id).where(CrawlRun.project_id == Project.id)
                   .order_by(CrawlRun.id.desc()).limit(1)
                   .correlate(Project).scalar_subquery())
    _latest_running = (_sel(CrawlRun.id)
                       .where(CrawlRun.project_id == Project.id,
                              CrawlRun.status == "running")
                       .order_by(CrawlRun.id.desc()).limit(1)
                       .correlate(Project).scalar_subquery())
    _row = (db.query(User, Project, CrawlRun)
            .join(Project, Project.user_id == User.id)
            .outerjoin(CrawlRun, CrawlRun.id == _f.coalesce(_latest_running,
                                                            _latest_any))
            .filter(_f.lower(User.email) == (email or "").strip().lower(),
                    Project.id == pid)
            .first())
    if not _row or not getattr(_row[0], "is_active", True):
        return JSONResponse({"detail": "not_found"}, status_code=404)
    user, project, _run_row = _row
    try:
        request.state.user_obj = user
    except Exception:  # noqa: BLE001
        pass
    # The poll is the one place a person sits and watches a scan, so it is also
    # where a run whose process died must be closed. The watchdog only ran when
    # a new scan started: a dyno killed mid-crawl left a row reading "running"
    # forever on the very screen showing it, and a hard death leaves no
    # exception for the phase to catch (Fathi, item 85, 2026-12-06).
    from app.core.crawler.crawl import close_dead_runs
    # Throttled to once every 30s per project: the poll fires every 1.5s and
    # this scan cannot find anything new inside half a minute (Fathi,
    # 2026-12-07).
    _now = time.monotonic()
    if _now - _DEAD_SCAN_AT.get(pid, 0.0) >= 30:
        _DEAD_SCAN_AT[pid] = _now
        close_dead_runs(db, pid)
    # The row a person is watching is the one that is RUNNING, not the newest
    # id: after a deploy the resume creates a fresh row while the interrupted
    # one still reads failed, so /status answered "failed" while pages were
    # climbing (Fathi, 2026-12-05).
    run = _run_row
    if not run:
        return JSONResponse({"status": "none", "done": 0, "cap": 0, "pct": 0})
    from app.core.crawler.cap import crawl_cap as _cap_for
    cap = _cap_for(db, user, project)
    done = run.pages_count or 0
    # run_id and error are for the screen and for measuring: a failed row used
    # to say nothing at all about why it failed (Fathi, 2026-12-05)
    # The bar used to be capped at 99% forever, so a finished scan still read
    # 99% and the screen looked stuck (Ahmed, 2026-12-07: "ظهور بطيء ومش شغال").
    # Done is 100. While the audit runs, the page counter is already maxed, so
    # the bar follows the checks instead of standing still.
    # Weighted by what each phase actually costs (Fathi, 2026-12-07): the page
    # crawl is the cheap part and the link probe is the expensive one. Before
    # this, a 25-page scan read 99% after 42 seconds and then stood there for
    # 6 minutes 45 seconds while the link pass ran.
    pct = min(40, round(40 * done / cap)) if cap else 0
    if run.status == "done":
        pct = 100
    out = {"status": run.status, "done": done, "cap": cap, "run_id": run.id,
           "error": run.error,
           "pct": pct}
    from app.core import progress as _pg
    lg = lang_of(request)
    snap = _pg.snapshot(run.id)
    # A finished run seen through a copy this process loaded while it was
    # still running: re-read the row, which the worker wrote last (run 70,
    # 2026-12-10: status done, 88 of 112 checks, 20 still "waiting").
    if (snap and run.status in ("done", "failed", "error")
            and snap.get("stage") != "done"):
        _pg.load(run.id)
        snap = _pg.snapshot(run.id) or snap
    # A blob left by the attempt before (stage "done") is not this run's
    # progress. On a resume it painted a finished checklist - 110/110 checks -
    # over a scan that had only just been claimed, so the bar stood at 40% and
    # the list said everything was already checked (measured on project 21,
    # 2026-12-10: status running, pct 40, checks 110/110).
    if snap and run.status in ("queued", "claimed", "running") and snap.get("stage") == "done":
        snap = None
    if snap is None and run.status in ("queued", "claimed", "running"):
        out.update(_pending_payload(lg))
    if snap:
        if run.status == "running" and snap.get("stage") == "audit":
            _ct = max(1, int(snap.get("checks_total") or 1))
            _cd = int(snap.get("checks_done") or 0)
            # The audit owns 40-85, not 40-60: it is the longest phase of a
            # resumed scan, and a band that narrow read as a frozen bar.
            out["pct"] = max(out["pct"], min(85, 40 + round(45 * _cd / _ct)))
        # the live checklist: every registered check by its Arabic name, its
        # state, and "page X of Y" — the same state the crawl thread writes.
        out.update(_live_payload(snap, lg))
    if run.status == "running":
        ph = _pg.get(run.id)
        if ph:
            _ld = int(ph.get("done") or 0)
            _lt = max(1, int(ph.get("total") or 0))
            out.update({"phase": "links", "links_done": _ld, "links_total": _lt,
                        "phase_text": i18n.t("progress.links", lg, d=_ld, t=_lt)})
            # 60-99 split over the probe passes: each pass owns a slice, so a
            # pass that restarts its counter cannot pull the bar backwards.
            _idx = int(ph.get("idx") or 0)
            _frac = min(1.0, _ld / _lt)
            out["pct"] = max(out["pct"], min(99, round(85 + 7 * (_idx + _frac))))
        elif done >= cap:
            out.update({"phase": "audit", "phase_text": i18n.t("progress.analyzing", lg)})
    if run.status in ("queued", "claimed"):
        out.update({"phase": "queued", "phase_text": i18n.t("progress.queued", lg)})
    out["error_text"] = _run_error_text(run.error, lg)
    _STATUS_CACHE[_ck] = (time.monotonic(), out)
    if len(_STATUS_CACHE) > 200:
        _STATUS_CACHE.clear()
    return JSONResponse(out)


_ERROR_KEYS = {
    "__time_budget__": "project.incomplete.budget",
    "__interrupted__": "project.incomplete.interrupted",
    "__audit_budget__": "project.incomplete.audit",
    "__audit_memory__": "project.incomplete.memory",
    "__visual_failed__": "project.incomplete.visual",
    "__stalled__": "project.incomplete.stalled",
}


def _run_error_text(code, lang: str) -> str:
    """Why the scan stopped, in the reader's language, or "" when it did not.

    The screen used to show the bare marker or nothing at all, so a stopped
    scan looked like a scan still working.
    """
    if not code:
        return ""
    key = _ERROR_KEYS.get(code)
    if key:
        try:
            return i18n.t(key, lang)
        except Exception:  # noqa: BLE001 - a missing key must not break the poll
            return ""
    return str(code)


def _pending_payload(lang: str) -> dict:
    """Every registered check as pending, for the first seconds of a scan.

    The checklist lives in the process running the scan and only reaches the
    row at a checkpoint, so the web process has nothing to draw while a
    resumed scan starts: measured on project 21 (2026-12-10) the poll answered
    with no checks at all for the first minute, which is the empty list the
    screen showed. Draw them all pending and let the checkpoints fill them in.
    """
    try:
        from app.core.audit.base import REGISTRY as _REG
        from app.core.audit import checks as _checks  # noqa: F401  (registers)
        rows = [{"id": cid,
                 "title": (c.title_ar if lang == "ar" else (c.title_en or c.title_ar)),
                 "state": "pending", "n": 0} for cid, c in _REG.items()]
    except Exception:  # noqa: BLE001 - a missing registry must not break the poll
        return {}
    return {"checks": rows, "checks_total": len(rows), "checks_done": 0,
            "checks_failed": 0, "checks_skipped": 0, "stage": "pending",
            "page": {"done": 0, "total": 0}}


def _live_payload(snap: dict, lang: str) -> dict:
    """Shape the in-memory checklist for the screen (JSON + first paint)."""
    checks = [{"id": c["id"],
               "title": c["ar"] if lang == "ar" else (c["en"] or c["ar"]),
               "state": c["state"], "n": c["n"]} for c in snap["checks"]]
    return {"stage": snap["stage"],
            "page": {"done": snap["page_done"], "total": snap["page_total"]},
            "checks": checks,
            "checks_done": snap["checks_done"],
            "checks_failed": snap["checks_failed"],
            "checks_skipped": snap["checks_skipped"],
            "checks_skipped_time": snap.get("checks_skipped_time", 0),
            "checks_waiting": snap.get("checks_waiting", 0),
            "checks_skipped_visual": snap.get("checks_skipped_visual", 0),
            "budget_s": snap.get("budget_s", 0),
            "checks_total": snap["checks_total"]}


@router.post("/projects/{pid}/limits")
def save_project_limits(request: Request, pid: int, db: Session = Depends(get_db),
                        max_pages: str = Form(""), time_budget_s: str = Form("")):
    """Per-project crawl limits (Ahmed, 2026-12-05).

    A big site needs more pages; a support test needs a 5-second budget to
    reproduce a truncated scan. Both live in project_settings, so neither
    needs a deploy or a change to the server's environment. Admin only: these
    two numbers decide how hard we hit someone's server.
    """
    if not auth.current_user(request):
        return RedirectResponse("/login", status_code=303)
    user = auth.current_user_obj(request, db)
    project = owned_project(db, pid, request)
    if not project or not (user and getattr(user, "is_admin", False)):
        return RedirectResponse(f"/projects/{pid}", status_code=303)
    from app.core import projsettings
    for key, raw in (("max_pages", max_pages), ("time_budget_s", time_budget_s)):
        val = (raw or "").strip()
        if val and not val.isdigit():  # empty clears the override
            continue
        projsettings.set_value(db, pid, key, val)
    return RedirectResponse(f"/projects/{pid}#limits", status_code=303)


@router.post("/projects/{pid}/crawl")
def start_crawl(request: Request, pid: int, db: Session = Depends(get_db)):
    if not auth.current_user(request):
        return RedirectResponse("/login", status_code=303)
    project = owned_project(db, pid, request)
    if not project:
        return RedirectResponse("/?notice=not_found", status_code=303)
    dest = f"/projects/{pid}/overview" if request.query_params.get("next") == "overview" else f"/projects/{pid}"
    # A scan that is alive holds the project: the second click is refused with
    # a message instead of starting a parallel run from page 0 (Fathi,
    # 2026-12-05). The heartbeat decides, so a deploy-dead row does not block.
    from app.core.crawler.crawl import live_run as _live_run
    if _live_run(db, pid, stale_minutes=2) is not None:
        sep = "&" if "?" in dest else "?"
        return RedirectResponse(dest + sep + "notice=scan_busy", status_code=303)
    user = auth.current_user_obj(request, db)
    from app.core.crawler.cap import crawl_cap as _cap_for
    cap = _cap_for(db, user, project)
    resume_id = None
    if request.query_params.get("fresh") == "1":
        # «إعادة الفحص من البداية»: every saved checkpoint for the project is
        # dropped before the new run, so the scan starts at check 1 and page 1.
        # A plain new run still inherits audit_resume_from from the run before
        # it (Ahmed, 2026-12-05), which made a "new" scan skip the checks that
        # were already done and land on 100% straight away.
        try:
            (db.query(CrawlRun).filter_by(project_id=pid)
             .update({"audit_resume_from": None, "frontier": None,
                      "live_checks": None}, synchronize_session=False))
            db.commit()
        except Exception:  # noqa: BLE001 - never block the scan over this
            db.rollback()
    last = (db.query(CrawlRun).filter_by(project_id=pid)
            .order_by(CrawlRun.id.desc()).first())
    if (request.query_params.get("resume") == "1" and last
            and last.status in ("failed", "done")
            and (last.pages_count or 0) > 0):
        resume_id = last.id

    # Which runner: the original in-process thread, or the separate worker
    # service that claims rows from crawl_runs. The default is the thread, so a
    # deploy changes nothing until CRAWL_RUNNER=worker is set, and going back
    # is that one env var (no deploy, no migration).
    _s = get_settings()
    if (getattr(_s, "crawl_runner", "thread") or "thread").strip().lower() == "worker":
        from app.core.crawler import queue as _cq
        if _cq.queued_for(db, pid) is not None:
            sep = "&" if "?" in dest else "?"
            return RedirectResponse(dest + sep + "notice=scan_busy", status_code=303)
        row = _cq.enqueue(db, pid, cap, resume_id=resume_id)
        # Off the request path on purpose: a sleeping free worker service takes
        # about a minute to answer, and the person who clicked must not wait
        # for that. A failed wake leaves the row queued, never an error.
        _cq.wake_async(getattr(_s, "worker_url", "") or "",
                       getattr(_s, "worker_secret", "") or "")
        return RedirectResponse(dest, status_code=303)

    from app.core.crawler.job import launch_crawl_thread
    launch_crawl_thread(pid, cap, resume_id)
    return RedirectResponse(dest, status_code=303)


@router.post("/projects/{pid}/pagespeed")
def start_pagespeed(request: Request, pid: int, db: Session = Depends(get_db)):
    if not auth.current_user(request):
        return RedirectResponse("/login", status_code=303)
    project = owned_project(db, pid, request)
    if not project:
        return RedirectResponse("/?notice=not_found", status_code=303)
    running = (db.query(PageSpeedResult)
               .filter_by(project_id=pid, status="running")
               .order_by(PageSpeedResult.id.desc()).first())
    if running and running.created_at and \
            dt.datetime.utcnow() - running.created_at < dt.timedelta(minutes=5):
        return RedirectResponse(f"/projects/{pid}#pagespeed", status_code=303)
    row = PageSpeedResult(project_id=pid, url=project.base_url, strategy="mobile")
    db.add(row)
    db.commit()
    rid = row.id

    def job():
        from app.db.session import SessionLocal
        from app.core.pagespeed import run_pagespeed
        session = SessionLocal()
        try:
            r = session.get(PageSpeedResult, rid)
            if not r:
                return
            s = get_settings()
            try:
                res = run_pagespeed(r.url, api_key=s.pagespeed_api_key,
                                    strategy=r.strategy)
                r.scores = res["scores"]
                r.metrics = res["metrics"]
                r.field_data = res["field"]
                r.status = "done"
            except Exception as e:
                r.status = "failed"
                r.error = safe_error(e, "pagespeed")
            r.finished_at = dt.datetime.utcnow()
            session.commit()
        finally:
            session.close()

    threading.Thread(target=job, daemon=True).start()
    return RedirectResponse(f"/projects/{pid}#pagespeed", status_code=303)


def _phrases(lang, pages, issues, cats, qw):
    """Count phrases with correct Arabic/English plurals (the sentence reads
    as one line, so the noun has to agree with its own number)."""
    def ar(n, one, two, few, many):
        if n == 1:
            return one
        if n == 2:
            return two
        if 3 <= n <= 10:
            return f"{n} {few}"
        return f"{n} {many}"

    def en(n, one, many):
        return f"{n} {one if n == 1 else many}"

    if lang == "ar":
        return (ar(pages, "صفحة واحدة", "صفحتان", "صفحات", "صفحة"),
                ar(issues, "مشكلة واحدة", "مشكلتان", "مشكلات", "مشكلة"),
                ar(cats, "قسم واحد", "قسمين", "أقسام", "قسمًا"),
                ar(qw, "كلمة واحدة", "كلمتان", "كلمات", "كلمة"))
    return (en(pages, "page", "pages"), en(issues, "issue", "issues"),
            en(cats, "category", "categories"), en(qw, "keyword", "keywords"))


def _opp_phrase(lang, n):
    if lang == "ar":
        return ("فرصة واحدة" if n == 1 else "فرصتان" if n == 2
                else f"{n} فرص" if 3 <= n <= 10 else f"{n} فرصة")
    return f"{n} {'opportunity' if n == 1 else 'opportunities'}"


@router.post("/api/tour/done")
def tour_done(request: Request, db: Session = Depends(get_db)):
    """Remember the onboarding tour per account (server side, not per browser)."""
    user = auth.current_user_obj(request, db)
    if not user:
        return Response(status_code=401)
    from app.db.models import UserFlag
    if not db.query(UserFlag.id).filter_by(user_id=user.id, key="tour_done").first():
        db.add(UserFlag(user_id=user.id, key="tour_done"))
        db.commit()
    return Response(status_code=204)


@router.get("/projects/{pid}/report", response_class=HTMLResponse)
def report_page(request: Request, pid: int, db: Session = Depends(get_db)):
    """Report (design section 3.2): the printed document, read on screen."""
    redir = require_user(request)
    if redir:
        return redir
    from app.main import templates
    from app.core.audit.base import REGISTRY
    from app.core.reports.categories import CATEGORY_ORDER, category_of
    from app.core.reports.report import SEVERITY_ORDER
    from app.db.models import GscQuery, Opportunity
    from sqlalchemy import func as _func
    from .routes_gsc import _technical_summary

    project = owned_project(db, pid, request)
    if not project:
        return RedirectResponse("/", status_code=303)
    lang = lang_of(request)
    user = auth.current_user_obj(request, db)
    limits = plan_limits(user)
    run = (db.query(CrawlRun).filter_by(project_id=pid, status="done")
           .order_by(CrawlRun.id.desc()).first())
    _t_tech = __import__("time").perf_counter()
    tech = _technical_summary(db, pid, lang)
    _slow("tech", _t_tech)
    if not run:
        from .routes_gsc import _zx_nav
        nav, nav_tabs = _zx_nav(pid)
        return templates.TemplateResponse(request, "report_zx.html", ctx(
            request, db, project=project, run=None, tech=None, groups=[],
            nav=nav, nav_tabs=nav_tabs, nav_current="report",
            pages_phrase="", top_pages_phrase="", issues_phrase="", cats_phrase="", qw_phrase="",
            categories=[], by_sev={}, score=None, log=[], keywords=[],
            opps=[], qw_count=0, can_pdf=bool(limits.get("pdf")),
            locked=False, has_kw=False, lock_kw="", lock_opp="",
            crawl_cap=limits.get("crawl_cap") or 0,
            page_title=i18n.t("zx.rep.title", lang)))

    # Only the three columns this page reads: details can carry a probe list per
    # issue, and pulling it for thousands of rows is pure transfer on a remote
    # database (parent, 2026-12-05: the report took over 110s on a 2446-issue run).
    # The page shows one row per check (at most ~50), so it must not pull every
    # issue row to build them: a 2446-issue run meant 2446 rows over the wire
    # on a remote database, which is what made this route time out (parent,
    # 2026-12-05). One GROUP BY answers the same question; the sample URLs are
    # fetched per visible group below, a handful of indexed reads.
    t_q = _t0 = __import__("time").perf_counter()
    agg = (db.query(Issue.check_id, Issue.severity, _func.count(Issue.id),
                    _func.count(_func.distinct(Issue.page_id)))
           .filter(Issue.crawl_run_id == run.id)
           .group_by(Issue.check_id, Issue.severity).all())
    _slow("issues", _t0)
    groups: dict = {}
    by_sev: dict = {}
    for cid, sev, n, pn in agg:
        g = groups.setdefault(cid, {"id": cid, "n": 0, "urls": [], "sev": "low",
                                    "pids": 0, "evidence": []})
        g["n"] += int(n or 0)
        g["pids"] += int(pn or 0)
        by_sev[sev] = by_sev.get(sev, 0) + int(n or 0)
        if sev in SEVERITY_ORDER and (
                g["sev"] not in SEVERITY_ORDER
                or SEVERITY_ORDER.index(sev) < SEVERITY_ORDER.index(g["sev"])):
            g["sev"] = sev
    # Sample URLs and the measured evidence, one round trip each: a window
    # function caps the rows per check_id, so a 2,446-issue run still sends a
    # handful of rows to a remote database instead of all of them.
    try:
        _rn = _func.row_number().over(partition_by=Issue.check_id,
                                      order_by=Issue.id).label("rn")
        _u = (db.query(Issue.check_id.label("cid"), Page.url.label("url"), _rn)
              .join(Page, Issue.page_id == Page.id)
              .filter(Issue.crawl_run_id == run.id, Page.url.isnot(None)).subquery())
        for cid, url in db.query(_u.c.cid, _u.c.url).filter(_u.c.rn <= 5).all():
            g = groups.get(cid)
            if g is not None and url and len(g["urls"]) < 5 and url not in g["urls"]:
                g["urls"].append(url)
        _rn2 = _func.row_number().over(partition_by=Issue.check_id,
                                       order_by=Issue.id).label("rn")
        _e = (db.query(Issue.check_id.label("cid"), Issue.details.label("det"), _rn2)
              .filter(Issue.crawl_run_id == run.id).subquery())
        for cid, det in db.query(_e.c.cid, _e.c.det).filter(_e.c.rn <= 30).all():
            g = groups.get(cid)
            if g is None or len(g["evidence"]) >= 3 or not isinstance(det, dict):
                continue
            # a measured finding carries its own proof: the selector, the value
            # the browser read and the limit it crossed
            if det.get("selector") and det.get("value"):
                line = f"{det['selector']} — {det['value']}"
                if det.get("threshold"):
                    line += f" — {det['threshold']}"
                if line not in g["evidence"]:
                    g["evidence"].append(line)
    except Exception:  # noqa: BLE001 - samples never break the report
        pass
    ordered = []
    for cid, g in groups.items():
        check = REGISTRY.get(cid)
        # the severity the audit stored is the one the counts are built from,
        # so a group always carries the worst severity it actually has
        sev = g.get("sev") or (check.severity if check else "low")
        ordered.append({
            "id": cid, "n": g["n"], "urls": g["urls"], "sev": sev,
            "pn": g["pids"],
            "category": category_of(cid),
            "label": ((check.title_ar if lang == "ar" else check.title_en) if check else cid),
            "explain": ((check.explain_ar if lang == "ar" else check.explain_en) if check else ""),
            "fix": ((check.fix_ar if lang == "ar" else check.fix_en) if check else ""),
            "evidence": g.get("evidence") or [],
        })
    ordered.sort(key=lambda g: (SEVERITY_ORDER.index(g["sev"])
                                if g["sev"] in SEVERITY_ORDER else 99, -g["n"]))
    categories = []
    for key in CATEGORY_ORDER:
        items = [g for g in ordered if g["category"] == key]
        if items:
            categories.append({"key": key, "rows": items,
                               "n": sum(i["n"] for i in items),
                               "_rank": (min(SEVERITY_ORDER.index(i["sev"]) if i["sev"] in SEVERITY_ORDER else 99
                                             for i in items), -sum(i["n"] for i in items))})
    # worst category first: the free plan opens the first one, so it is the one that matters most
    categories.sort(key=lambda c: c["_rank"])

    # progress log: the last five finished scans with their issue counts
    _t_log = __import__("time").perf_counter()
    runs = (db.query(CrawlRun).filter_by(project_id=pid, status="done")
            .order_by(CrawlRun.id.desc()).limit(5).all())
    ids = [r.id for r in runs]
    counts = dict(db.query(Issue.crawl_run_id, _func.count(Issue.id))
                  .filter(Issue.crawl_run_id.in_(ids))
                  .group_by(Issue.crawl_run_id).all()) if ids else {}
    log = [{"date": r.finished_at.strftime("%Y-%m-%d") if r.finished_at else "",
            "pages": r.pages_count or 0, "issues": counts.get(r.id, 0)} for r in runs]

    _slow("log", _t_log)
    since = dt.datetime.utcnow() - dt.timedelta(days=28)
    _t_kw = __import__("time").perf_counter()
    kw = (db.query(GscQuery.query, _func.sum(GscQuery.impressions),
                   _func.min(GscQuery.position), _func.sum(GscQuery.clicks))
          .filter(GscQuery.project_id == pid, GscQuery.date >= since)
          .group_by(GscQuery.query)
          .order_by(_func.sum(GscQuery.impressions).desc()).limit(5).all())
    _slow("gsc", _t_kw)
    keywords = [{"q": r[0], "imps": int(r[1] or 0), "pos": round(r[2] or 0, 1),
                 "clicks": int(r[3] or 0)} for r in kw]
    _t_opp = __import__("time").perf_counter()
    opps_all = (db.query(Opportunity).filter_by(project_id=pid, status="open")
                .order_by(Opportunity.score.desc()).all())
    _slow("opps", _t_opp)
    opps = [{"target": o.target, "type": o.type,
             "pos": (o.evidence or {}).get("avg_position", "")} for o in opps_all[:3]]
    from .routes_gsc import _zx_nav
    nav, nav_tabs = _zx_nav(pid)
    pages_phrase, issues_phrase, cats_phrase, qw_phrase = _phrases(
        lang, run.pages_count or 0, sum(by_sev.values()), len(categories), len(opps_all))
    # the biggest issue's own page count (not the total pages scanned)
    top_pages_phrase = (_phrases(lang, ordered[0]["pn"], 0, 0, 0)[0]
                        if ordered and ordered[0]["pn"] else pages_phrase)
    has_kw = bool(keywords)
    locked = not limits.get("pdf")
    lock_kw = lock_opp = ""
    if locked:
        # Free plan: the server sends counts only. Paid rows, fix steps and
        # tables never reach the HTML, so there is nothing to un-hide.
        n_kw = (db.query(_func.count(_func.distinct(GscQuery.query)))
                .filter(GscQuery.project_id == pid, GscQuery.date >= since).scalar() or 0)
        lock_kw = _phrases(lang, 0, 0, 0, n_kw)[3]
        lock_opp = _opp_phrase(lang, len(opps_all))
        ordered = ordered[:3]
        categories = [
            (c if i == 0 else {"key": c["key"], "n": c["n"], "rows": [], "locked": True,
                               "n_phrase": _phrases(lang, 0, c["n"], 0, 0)[1]})
            for i, c in enumerate(categories)]
        keywords, opps = [], []
    _slow_report(request, "report_page")
    # the report chips speak the issues page's bands too: «عالية» = critical+high,
    # «منخفضة» = low+info (N5, 2026-12-07)
    bands = {"high": by_sev.get("critical", 0) + by_sev.get("high", 0),
             "medium": by_sev.get("medium", 0),
             "low": by_sev.get("low", 0) + by_sev.get("info", 0)}
    return templates.TemplateResponse(request, "report_zx.html", ctx(
        request, db, project=project, run=run, tech=tech, groups=ordered,
        locked=locked, has_kw=has_kw, lock_kw=lock_kw, lock_opp=lock_opp,
        categories=categories, by_sev=by_sev, bands=bands,
        nav=nav, nav_tabs=nav_tabs, nav_current="report",
        pages_phrase=pages_phrase, top_pages_phrase=top_pages_phrase, issues_phrase=issues_phrase,
        cats_phrase=cats_phrase, qw_phrase=qw_phrase,
        score=(tech or {}).get("score"), log=log, keywords=keywords, opps=opps,
        qw_count=len(opps_all), can_pdf=bool(limits.get("pdf")),
        crawl_cap=limits.get("crawl_cap") or 0,
        page_title=i18n.t("zx.rep.title", lang)))


@router.get("/projects/{pid}/report.pdf")
def report_pdf(request: Request, pid: int, db: Session = Depends(get_db)):
    redir = require_user(request)
    if redir:
        return redir
    project = owned_project(db, pid, request)
    run = (db.query(CrawlRun).filter_by(project_id=pid, status="done")
           .order_by(CrawlRun.id.desc()).first())
    if not project or not run:
        return RedirectResponse(f"/projects/{pid}", status_code=303)
    user = auth.current_user_obj(request, db)
    if not plan_limits(user)["pdf"]:
        return RedirectResponse(f"/projects/{pid}?notice=upgrade_pdf",
                                status_code=303)
    issues = (db.query(Issue, Page).outerjoin(Page, Issue.page_id == Page.id)
              .options(load_only(Issue.check_id, Issue.severity, Issue.details),
                       load_only(Page.url))
              .filter(Issue.crawl_run_id == run.id).all())
    html = build_report(project, run, issues, diff_with_previous(db, run),
                        lang=lang_of(request),
                        max_pages=plan_limits(user)["crawl_cap"],
                        platform=project.platform or "")
    out = f"/tmp/seo-agent-report-{pid}-{run.id}.pdf"
    if html_to_pdf(html, out):
        return FileResponse(out, media_type="application/pdf",
                            filename=f"seo-report-{run.id}.pdf",
                            background=_rm_after(out))
    return HTMLResponse(html)  # fallback: printable HTML


def _rm_after(path: str):
    """Delete the temp PDF once it has been sent (the 512MB instance's /tmp is small)."""
    import os
    from starlette.background import BackgroundTask
    return BackgroundTask(lambda: os.path.exists(path) and os.remove(path))


def _client_report_html(request, db, pid, user):
    project = owned_project(db, pid, request)
    run = (db.query(CrawlRun).filter_by(project_id=pid, status="done")
           .order_by(CrawlRun.id.desc()).first())
    if not project or not run:
        return None, None
    issues = (db.query(Issue, Page).outerjoin(Page, Issue.page_id == Page.id)
              .options(load_only(Issue.check_id, Issue.severity, Issue.details),
                       load_only(Page.url))
              .filter(Issue.crawl_run_id == run.id).all())
    has_prev = db.query(CrawlRun.id).filter(
        CrawlRun.project_id == pid, CrawlRun.id < run.id,
        CrawlRun.status == "done").first() is not None
    html = build_client_report(project, run, issues, diff_with_previous(db, run),
                               lang=lang_of(request),
                               by=request.query_params.get("by", ""),
                               has_prev=has_prev)
    return html, run


@router.get("/projects/{pid}/client-report", response_class=HTMLResponse)
def client_report_page(request: Request, pid: int, db: Session = Depends(get_db)):
    redir = require_user(request)
    if redir:
        return redir
    user = auth.current_user_obj(request, db)
    gate = service_gate(request, db, "svc_client_report")
    if gate:
        return gate
    if not plan_limits(user)["pdf"]:
        return RedirectResponse(f"/projects/{pid}?notice=upgrade_pdf", status_code=303)
    html, run = _client_report_html(request, db, pid, user)
    if html is None:
        return RedirectResponse(f"/projects/{pid}", status_code=303)
    return HTMLResponse(html)


@router.get("/projects/{pid}/client-report.pdf")
def client_report_pdf(request: Request, pid: int, db: Session = Depends(get_db)):
    redir = require_user(request)
    if redir:
        return redir
    user = auth.current_user_obj(request, db)
    gate = service_gate(request, db, "svc_client_report")
    if gate:
        return gate
    if not plan_limits(user)["pdf"]:
        return RedirectResponse(f"/projects/{pid}?notice=upgrade_pdf", status_code=303)
    html, run = _client_report_html(request, db, pid, user)
    if html is None:
        return RedirectResponse(f"/projects/{pid}", status_code=303)
    out = f"/tmp/seo-agent-client-report-{pid}-{run.id}.pdf"
    if html_to_pdf(html, out):
        return FileResponse(out, media_type="application/pdf",
                            filename=f"client-report-{run.id}.pdf",
                            background=_rm_after(out))
    return HTMLResponse(html)


@router.post("/projects/{pid}/edit")
def edit_project(request: Request, pid: int, db: Session = Depends(get_db),
                 name: str = Form(""), base_url: str = Form(""),
                 language: str = Form("ar"), country: str = Form("EG")):
    if not auth.current_user(request):
        return RedirectResponse("/login", status_code=303)
    project = owned_project(db, pid, request)
    if not project:
        return RedirectResponse("/?notice=not_found", status_code=303)
    new_base = base_url.strip().rstrip("/")
    if new_base:
        from app.core.netguard import url_check
        why = url_check(new_base)
        if why:
            return RedirectResponse(f"/projects/{pid}?notice=url_{why}", status_code=303)
    project.name = name.strip() or project.name
    project.base_url = new_base or project.base_url
    project.default_language = language
    project.country = country if country in COUNTRY_CODES else project.country
    db.commit()
    return RedirectResponse(f"/projects/{pid}", status_code=303)


# ---- Phase 1: JSON-LD schema generator (per project) ----
@router.get("/projects/{pid}/schema", response_class=HTMLResponse)
def schema_page(request: Request, pid: int, db: Session = Depends(get_db)):
    redir = require_user(request)
    if redir:
        return redir
    project = owned_project(db, pid, request)
    if not project:
        return RedirectResponse("/?notice=not_found", status_code=303)
    from app.main import templates
    run = (db.query(CrawlRun).filter_by(project_id=pid, status="done")
           .order_by(CrawlRun.id.desc()).first())
    pages = []
    if run:
        pages = (db.query(Page.id, Page.url, Page.title)
                 .filter(Page.crawl_run_id == run.id, Page.status_code == 200)
                 .order_by(Page.id).limit(100).all())
    result = problems = None
    try:
        page_id = int(request.query_params.get("page_id") or 0) or None
    except ValueError:
        page_id = None
    if page_id:
        from app.core import schema_gen
        page = db.query(Page).filter_by(id=page_id, crawl_run_id=run.id if run else -1).first()
        if page:
            result = schema_gen.build_for_page(page, project)
            if result:
                problems = schema_gen.validate(result)
    return templates.TemplateResponse(request, "schema.html",
        ctx(request, db, project=project, pages=pages, result=result,
            problems=problems, page_title=i18n.t("schema.title", lang_of(request))))


@router.post("/projects/{pid}/schema", response_class=HTMLResponse)
async def schema_generate(request: Request, pid: int, db: Session = Depends(get_db)):
    redir = require_user(request)
    if redir:
        return redir
    project = owned_project(db, pid, request)
    if not project:
        return RedirectResponse("/?notice=not_found", status_code=303)
    from app.main import templates
    from app.core import schema_gen
    form = await request.form()
    stype = form.get("type", "Organization")
    g = lambda k: (form.get(k) or "").strip()
    if stype == "Organization":
        result = schema_gen.generate_organization(
            g("name") or project.name, g("url") or project.base_url,
            same_as=[u for u in g("same_as").splitlines() if u.strip()],
            logo=g("logo"))
    elif stype == "Article":
        result = schema_gen.generate_article(
            g("page_url"), g("title"), g("description"),
            g("date_published"), g("date_modified"), g("author_name"), g("author_url"))
    elif stype == "FAQPage":
        pairs = []
        for line in g("faq_pairs").splitlines():
            if "|" in line:
                q, a = line.split("|", 1)
                pairs.append({"q": q.strip(), "a": a.strip()})
        result = schema_gen.generate_faqpage(pairs)
    elif stype == "HowTo":
        result = schema_gen.generate_howto(
            g("name"), [st.strip() for st in g("steps").splitlines() if st.strip()],
            g("description"))
    elif stype == "Product":
        result = schema_gen.generate_product(
            g("name"), g("description"), g("brand"), g("price"), g("currency"))
    else:
        result = None
    problems = schema_gen.validate(result) if result else [i18n.t("schema.no_result", lang_of(request))]
    run = (db.query(CrawlRun).filter_by(project_id=pid, status="done")
           .order_by(CrawlRun.id.desc()).first())
    pages = []
    if run:
        pages = (db.query(Page.id, Page.url, Page.title)
                 .filter(Page.crawl_run_id == run.id, Page.status_code == 200)
                 .order_by(Page.id).limit(100).all())
    return templates.TemplateResponse(request, "schema.html",
        ctx(request, db, project=project, pages=pages, result=result,
            problems=problems, page_title=i18n.t("schema.title", lang_of(request))))


# ---- Phase 1: AI bots robots.txt + visit beacon (per project) ----
@router.api_route("/projects/{pid}/robots", methods=["GET", "POST"],
                  response_class=HTMLResponse)
async def robots_ai_page(request: Request, pid: int, db: Session = Depends(get_db)):
    redir = require_user(request)
    if redir:
        return redir
    project = owned_project(db, pid, request)
    if not project:
        return RedirectResponse("/?notice=not_found", status_code=303)
    from app.main import templates
    from app.core import ai_bots
    from app.db.models import BotVisit
    valid = {b[0] for b in ai_bots.BOTS}
    if request.method == "POST":
        form = await request.form()
        blocked = [b[0] for b in ai_bots.BOTS
                   if form.get(f"block_{b[0]}") and b[0] not in ai_bots.SEARCH_BOTS]
        # Saved per project (Kareem UX round): the choice used to be rebuilt
        # from the query string and forgotten on reload.
        project.blocked_bots = blocked
        db.commit()
    else:
        blocked = [b for b in (project.blocked_bots or [])
                   if b in valid and b not in ai_bots.SEARCH_BOTS]
        if not blocked:
            qp = request.query_params.getlist("block")
            blocked = [b for b in qp if b in valid and b not in ai_bots.SEARCH_BOTS]
    snippet = ai_bots.build_robots_snippet(blocked, lang_of(request))
    since = dt.datetime.utcnow() - dt.timedelta(days=30)
    rows = (db.query(BotVisit.bot, BotVisit.ts)
            .filter(BotVisit.project_id == pid, BotVisit.ts >= since).all())
    stats = {}
    w7 = dt.datetime.utcnow() - dt.timedelta(days=7)
    for bot, ts in rows:
        st = stats.setdefault(bot, {"bot": bot, "n30": 0, "n7": 0, "last": None})
        st["n30"] += 1
        if ts and ts >= w7:
            st["n7"] += 1
        if ts and (st["last"] is None or ts > st["last"]):
            st["last"] = ts
    bot_names = {b[0]: (b[4] if lang_of(request) == "ar" else b[3]) for b in ai_bots.BOTS}
    bot_descs = {b[0]: ai_bots.bot_description(b[4] if lang_of(request) == "ar" else b[3], b[1])
                 for b in ai_bots.BOTS}
    base = str(request.base_url).rstrip("/")
    return templates.TemplateResponse(request, "robots_ai.html",
        ctx(request, db, project=project, bots=ai_bots.BOTS, blocked=blocked,
            search_bots=set(ai_bots.SEARCH_BOTS),
            snippet=snippet, stats=sorted(stats.values(), key=lambda x: -x["n30"]),
            bot_names=bot_names, bot_descs=bot_descs, beacon_base=base,
            page_title=i18n.t("robots.title", lang_of(request))))


_GIF_1PX = bytes.fromhex("4749463839610100010080000000000000000021f90401000000002c00000000010001000002024401003b")


_BEACON_TOKEN_RE = re.compile(r"[0-9a-f]{16}")


@router.get("/b/{token}.gif")
def bot_beacon_gif(request: Request, token: str, db: Session = Depends(get_db)):
    """Public per-project beacon (token is the capability). Logs only known
    AI-crawler UAs; everything else gets the pixel with no row written."""
    import datetime as dt
    from app.core import ai_bots
    from app.db.models import BotVisit
    if not _BEACON_TOKEN_RE.fullmatch(token):
        return Response(content=_GIF_1PX, media_type="image/gif",
                        headers={"Cache-Control": "no-store"})
    ua = request.headers.get("user-agent", "")[:300]
    bot = ai_bots.detect_bot(ua)
    if bot:
        project = db.query(Project).filter_by(bot_token=token).first()
        if project:
            url = (request.query_params.get("u") or "")[:500]
            db.add(BotVisit(project_id=project.id, bot=bot, url=url, ua=ua))
            # Retention (Kareem): keep only the last 30 days of beacon rows so
            # bot_visits cannot grow unbounded and eat the free DB quota again.
            db.query(BotVisit).filter(
                BotVisit.project_id == project.id,
                BotVisit.ts < dt.datetime.utcnow() - dt.timedelta(days=30),
            ).delete(synchronize_session=False)
            db.commit()
    return Response(content=_GIF_1PX, media_type="image/gif",
                    headers={"Cache-Control": "no-store"})


@router.get("/b/{token}.js")
def bot_beacon_js(request: Request, token: str):
    if not _BEACON_TOKEN_RE.fullmatch(token):
        raise HTTPException(404)
    # Canonical base comes from APP_BASE_URL only (Kareem): the Host header is
    # client input, and a missing setting must fail loudly, not fall back.
    base = get_settings().app_base_url.rstrip("/")
    if not base:
        raise HTTPException(500, "APP_BASE_URL is not configured")
    js = ("(function(){try{var u=location.href.split('#')[0];"
          "var i=new Image();i.src='" + base + "/b/" + token + ".gif?u='+encodeURIComponent(u);"
          "i.style.display='none';}catch(e){}})();")
    return Response(content=js, media_type="application/javascript",
                    headers={"Cache-Control": "no-store"})


def _delete_project_data(db: Session, pid: int) -> None:
    """Remove every row tied to a project. Caller commits.

    Order comes from the schema, not from the order tables were written in:
    children of crawl_runs and of the code checker go first, then every table
    with a project_id column, walked in reverse dependency order
    (Base.metadata.sorted_tables), so a new child table cannot break deletion
    again (Kareem blocker, then the second review)."""
    from sqlalchemy import or_
    from app.db.session import Base
    from app.db.models import CodeCheck, CodeCheckRun, CodePage, CouponCode

    # Subqueries, not Python id lists: a big project would blow past Postgres'
    # 32767 bind-parameter limit with IN (<thousands of ids>).
    runs = db.query(CrawlRun.id).filter_by(project_id=pid).scalar_subquery()
    for model in (Issue, Page):
        db.query(model).filter(model.crawl_run_id.in_(runs)).delete(
            synchronize_session=False)

    # code_checks point at a run, a code and a page: match on any of the three,
    # so a row from another project's run that references this project's code
    # or page cannot block the delete of coupon_codes / code_pages.
    check_runs = db.query(CodeCheckRun.id).filter_by(project_id=pid).scalar_subquery()
    codes = db.query(CouponCode.id).filter_by(project_id=pid).scalar_subquery()
    pages = db.query(CodePage.id).filter_by(project_id=pid).scalar_subquery()
    db.query(CodeCheck).filter(or_(
        CodeCheck.run_id.in_(check_runs),
        CodeCheck.code_id.in_(codes),
        CodeCheck.page_id.in_(pages),
    )).delete(synchronize_session=False)

    for table in reversed(Base.metadata.sorted_tables):
        if table.name == "projects" or "project_id" not in table.c:
            continue
        db.execute(table.delete().where(table.c.project_id == pid))


@router.post("/projects/{pid}/delete")
def delete_project(request: Request, pid: int, db: Session = Depends(get_db)):
    if not auth.current_user(request):
        return RedirectResponse("/login", status_code=303)
    project = owned_project(db, pid, request)
    if not project:
        return RedirectResponse("/?notice=not_found", status_code=303)
    # One transaction: every delete below is flushed but only the single commit
    # makes it permanent, so a failure half way rolls everything back instead
    # of leaving a half-deleted project.
    try:
        _delete_project_data(db, pid)
        db.delete(project)
        db.commit()
    except Exception:
        db.rollback()
        raise
    return RedirectResponse("/?notice=deleted", status_code=303)


# ---- password reset by emailed code (an admin can send one from the panel) ----
@router.get("/reset-code", response_class=HTMLResponse)
def reset_code_page(request: Request):
    from app.main import templates
    return templates.TemplateResponse(
        request, "reset_code.html",
        ctx(request, page_title=i18n.t("reset.code_title", lang_of(request)),
            err=request.query_params.get("err")))


@router.post("/reset-code")
def do_reset_code(request: Request, email: str = Form(...), code: str = Form(...),
                  password: str = Form(...), password2: str = Form(...),
                  db: Session = Depends(get_db)):
    """Same rules as the link flow; the code is the one an admin mailed."""
    from app.core import authlimit
    email = email.strip().lower()
    ip = (request.client.host if request.client else "") or ""
    if authlimit.blocked("resetcode", email, ip):
        return RedirectResponse("/reset-code?err=too_many", status_code=303)
    # password rules first: a weak password must not burn the emailed code
    if (len(password) < 8 or not any(c.isalpha() for c in password)
            or not any(c.isdigit() for c in password)):
        return RedirectResponse("/reset-code?err=weak", status_code=303)
    if password != password2:
        return RedirectResponse("/reset-code?err=mismatch", status_code=303)
    user = auth.find_by_email(db, email)
    if not (user and auth.verify_code(db, email, "reset", code)):
        authlimit.record("resetcode", email, ip)
        return RedirectResponse("/reset-code?err=code", status_code=303)
    user.password_hash = auth.hash_password(password)
    user.reset_token = None
    user.reset_expires = None
    db.commit()
    return RedirectResponse("/login?reset=1", status_code=303)

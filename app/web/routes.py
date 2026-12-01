import datetime as dt
import threading
from urllib.parse import quote
from zoneinfo import ZoneInfo
from fastapi import APIRouter, Request, Depends, Form, Response
from fastapi.responses import HTMLResponse, RedirectResponse, FileResponse
from sqlalchemy.orm import Session
from app.db.session import get_db
from app.db.models import Project, CrawlRun, Issue, Page
from app.core.crawler.crawl import run_crawl
from app.core.crawler.detect import detect_platform
from app.core.audit.runner import run_audit, diff_with_previous
from app.core.reports.report import build_report, html_to_pdf
from app.config import get_settings
from app import i18n
from . import auth, mailer

router = APIRouter()

CAIRO = ZoneInfo("Africa/Cairo")
PLATFORM_NAMES = {"wordpress": "WordPress", "woocommerce": "WooCommerce",
                  "salla": "Salla", "zid": "Zid", "shopify": "Shopify",
                  "generic": "Generic", "auto": "Auto"}
STALE_RUNNING_MINUTES = 30


def platform_name(slug: str) -> str:
    return PLATFORM_NAMES.get((slug or "").lower(), slug or "")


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
    lang = request.cookies.get("sa_lang", get_settings().app_default_lang)
    return lang if lang in i18n.SUPPORTED else i18n.DEFAULT


def ctx(request: Request, db=None, **kw):
    lang = lang_of(request)
    user_obj = auth.current_user_obj(request, db) if db is not None else None
    base = {"request": request, "lang": lang, "rtl": i18n.is_rtl(lang),
            "t": lambda k, **a: i18n.t(k, lang, **a),
            "fmt_dt": make_fmt_dt(lang), "platform_name": platform_name,
            "user": (user_obj.email if user_obj else auth.current_user(request)),
            "is_admin": bool(user_obj and user_obj.is_admin),
            "user_plan": (user_obj.plan if user_obj else None),
            "limits": plan_limits(user_obj),
            "is_free": is_free_user(user_obj),
            "page_title": None}
    base.update(kw)
    return base


def require_user(request: Request):
    if not auth.current_user(request):
        return RedirectResponse("/login", status_code=303)
    return None


def owned_project(db, pid: int, request: Request):
    """The project only if it belongs to the signed-in user; else None."""
    user = auth.current_user_obj(request, db)
    if not user:
        return None
    p = db.get(Project, pid)
    return p if p and p.user_id == user.id else None


def require_admin(request: Request, db):
    user = auth.current_user_obj(request, db)
    if not user or not user.is_admin:
        return RedirectResponse("/", status_code=303), None
    return None, user


# Subscription structure (no billing yet): plans defined here, stored on the user,
# managed from the admin dashboard.
PLANS = {
    "free": {"order": 0, "name_key": "plan.free"},
    "pro": {"order": 1, "name_key": "plan.pro"},
    "business": {"order": 2, "name_key": "plan.business"},
}

# Feature gates per plan (Ahmed, 2 Dec): free = short sample analysis only,
# no action plan, no export. Enforced server-side everywhere.
PLAN_LIMITS = {
    "free": {"projects": 1, "crawl_cap": 25, "report_issues": 5,
             "queries": 5, "tasks": False, "pdf": False},
    "pro": {"projects": 5, "crawl_cap": 500, "report_issues": 50,
            "queries": 20, "tasks": True, "pdf": True},
    "business": {"projects": 50, "crawl_cap": 1000, "report_issues": None,
                 "queries": None, "tasks": True, "pdf": True},
}


def plan_limits(user) -> dict:
    if user and user.is_admin:
        return PLAN_LIMITS["business"]  # the owner previews everything
    plan = user.plan if user and user.plan in PLANS else "free"
    return PLAN_LIMITS[plan]


def is_free_user(user) -> bool:
    return bool(user) and not user.is_admin and user.plan == "free"


@router.get("/lang/{lang}")
def set_lang(lang: str, request: Request):
    target = request.headers.get("referer") or "/"
    resp = RedirectResponse(target, status_code=303)
    if lang in i18n.SUPPORTED:
        resp.set_cookie("sa_lang", lang, max_age=365 * 86400)
    return resp


@router.get("/login", response_class=HTMLResponse)
def login_page(request: Request):
    from app.main import templates
    return templates.TemplateResponse(
        request, "login.html",
        ctx(request, page_title=i18n.t("login.title", lang_of(request))))


@router.post("/login")
def do_login(request: Request, response: Response,
             email: str = Form(...), password: str = Form(...),
             db: Session = Depends(get_db)):
    user = auth.check_credentials(db, email.strip().lower(), password)
    if user:
        user.last_login_at = dt.datetime.utcnow()
        db.commit()
        resp = RedirectResponse("/", status_code=303)
        auth.login(resp, user.email)
        return resp
    return RedirectResponse("/login?err=1", status_code=303)


@router.get("/logout")
def do_logout(response: Response):
    resp = RedirectResponse("/login", status_code=303)
    auth.logout(resp)
    return resp


@router.get("/", response_class=HTMLResponse)
def projects_page(request: Request, db: Session = Depends(get_db)):
    from app.main import templates
    user = auth.current_user_obj(request, db)
    if not user:
        return templates.TemplateResponse(request, "landing.html", ctx(request))
    projects = (db.query(Project).filter_by(user_id=user.id)
                .order_by(Project.id.desc()).all())
    can_add = (user.email_confirmed
               and len(projects) < plan_limits(user)["projects"])
    return templates.TemplateResponse(
        request, "projects.html",
        ctx(request, db, projects=projects,
            notice=request.query_params.get("notice"),
            can_add=can_add,
            needs_confirm=not user.email_confirmed,
            dev_confirm_link=(f"/confirm/{user.confirm_token}"
                              if (not user.email_confirmed and user.confirm_token
                                  and not mailer.smtp_configured()) else None),
            page_title=i18n.t("nav.projects", lang_of(request))))


@router.get("/signup", response_class=HTMLResponse)
def signup_page(request: Request, db: Session = Depends(get_db)):
    if auth.current_user_obj(request, db):
        return RedirectResponse("/", status_code=303)
    from app.main import templates
    return templates.TemplateResponse(
        request, "signup.html",
        ctx(request, page_title=i18n.t("signup.title", lang_of(request))))


@router.post("/signup")
def do_signup(request: Request, response: Response,
              email: str = Form(...), password: str = Form(...),
              password2: str = Form(...), db: Session = Depends(get_db)):
    from app.db.models import User
    email = email.strip().lower()
    if "@" not in email or "." not in email.split("@")[-1]:
        return RedirectResponse("/signup?err=invalid", status_code=303)
    domain = email.split("@")[-1]
    if domain != "gmail.com":
        return RedirectResponse("/signup?err=nongoogle", status_code=303)
    if (len(password) < 8 or not any(c.isalpha() for c in password)
            or not any(c.isdigit() for c in password)):
        return RedirectResponse("/signup?err=weak", status_code=303)
    if password != password2:
        return RedirectResponse("/signup?err=mismatch", status_code=303)
    if db.query(User).filter_by(email=email).first():
        return RedirectResponse("/signup?err=exists", status_code=303)
    user = auth.create_user(db, email, password)
    user.last_login_at = dt.datetime.utcnow()
    db.commit()
    base = str(request.base_url).rstrip("/")
    lang = lang_of(request)
    mailer.send_email(
        email, i18n.t("mail.confirm_subject", lang),
        i18n.t("mail.confirm_body", lang, link=f"{base}/confirm/{user.confirm_token}"))
    resp = RedirectResponse("/", status_code=303)
    auth.login(resp, email)
    return resp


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
    user = db.query(User).filter_by(email=email.strip().lower()).first()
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


@router.post("/projects")
def create_project(request: Request, db: Session = Depends(get_db),
                   name: str = Form(...), base_url: str = Form(...),
                   platform: str = Form("auto"), language: str = Form("ar"),
                   country: str = Form("EG")):
    user = auth.current_user_obj(request, db)
    if not user:
        return RedirectResponse("/login", status_code=303)
    if not user.email_confirmed:
        return RedirectResponse("/?notice=confirm_first", status_code=303)
    if platform == "auto":
        try:
            platform = detect_platform(base_url)
        except Exception:
            platform = "generic"
    count = db.query(Project).filter_by(user_id=user.id).count()
    if count >= plan_limits(user)["projects"]:
        return RedirectResponse("/?notice=project_limit", status_code=303)
    p = Project(name=name, base_url=base_url.rstrip("/"), platform=platform,
                default_language=language, country=country, user_id=user.id)
    db.add(p)
    db.commit()
    return RedirectResponse(f"/projects/{p.id}", status_code=303)


@router.get("/projects/{pid}", response_class=HTMLResponse)
def project_page(request: Request, pid: int, db: Session = Depends(get_db)):
    redir = require_user(request)
    if redir:
        return redir
    from app.main import templates
    project = owned_project(db, pid, request)
    if not project:
        return RedirectResponse("/?notice=not_found", status_code=303)
    user = auth.current_user_obj(request, db)
    run = (db.query(CrawlRun).filter_by(project_id=pid)
           .order_by(CrawlRun.id.desc()).first())
    if run and run.status == "running" and run.started_at and             dt.datetime.utcnow() - run.started_at > dt.timedelta(minutes=STALE_RUNNING_MINUTES):
        run.status = "failed"
        run.error = "__interrupted__"
        db.commit()
    issues = []
    diff = {"new": [], "fixed": []}
    issues_total = 0
    if run:
        from app.core.reports.report import SEVERITY_ORDER
        rows = (db.query(Issue, Page).outerjoin(Page, Issue.page_id == Page.id)
                .filter(Issue.crawl_run_id == run.id).all())
        rows.sort(key=lambda r: (SEVERITY_ORDER.index(r[0].severity)
                                 if r[0].severity in SEVERITY_ORDER else 99))
        issues_total = len(rows)
        cap = plan_limits(user)["report_issues"]
        issues = rows[:cap] if cap else rows
        diff = diff_with_previous(db, run)
    from app.core.audit.base import REGISTRY
    lang = lang_of(request)
    issue_titles = {cid: (c.title_ar if lang == "ar" else c.title_en)
                    for cid, c in REGISTRY.items()}
    return templates.TemplateResponse(request, "project.html",
                                      ctx(request, db, project=project, run=run,
                                          issues=issues, diff=diff,
                                          issues_total=issues_total,
                                          issue_titles=issue_titles))


@router.post("/projects/{pid}/crawl")
def start_crawl(request: Request, pid: int, db: Session = Depends(get_db)):
    if not auth.current_user(request):
        return RedirectResponse("/login", status_code=303)
    project = owned_project(db, pid, request)
    if not project:
        return RedirectResponse("/?notice=not_found", status_code=303)
    running = (db.query(CrawlRun)
               .filter_by(project_id=pid, status="running")
               .order_by(CrawlRun.id.desc()).first())
    if running and running.started_at and             dt.datetime.utcnow() - running.started_at < dt.timedelta(minutes=STALE_RUNNING_MINUTES):
        return RedirectResponse(f"/projects/{pid}", status_code=303)
    s = get_settings()
    user = auth.current_user_obj(request, db)
    cap = min(s.max_crawl_pages, plan_limits(user)["crawl_cap"])

    def job():
        from app.db.session import SessionLocal
        session = SessionLocal()
        try:
            proj = session.get(Project, pid)
            run = run_crawl(session, proj, max_pages=cap,
                            rps=s.crawl_rate_limit_rps)
            if run.status == "done":
                run_audit(session, run, proj.base_url)
        finally:
            session.close()

    threading.Thread(target=job, daemon=True).start()
    return RedirectResponse(f"/projects/{pid}", status_code=303)


@router.get("/projects/{pid}/report", response_class=HTMLResponse)
def report_page(request: Request, pid: int, db: Session = Depends(get_db)):
    redir = require_user(request)
    if redir:
        return redir
    project = owned_project(db, pid, request)
    run = (db.query(CrawlRun).filter_by(project_id=pid, status="done")
           .order_by(CrawlRun.id.desc()).first())
    if not project or not run:
        return RedirectResponse(f"/projects/{pid}", status_code=303)
    issues = (db.query(Issue, Page).outerjoin(Page, Issue.page_id == Page.id)
              .filter(Issue.crawl_run_id == run.id).all())
    diff = diff_with_previous(db, run)
    lang = lang_of(request)
    user = auth.current_user_obj(request, db)
    limits = plan_limits(user)
    total = len(issues)
    shown = issues[:limits["report_issues"]] if limits["report_issues"] else issues
    html = build_report(project, run, shown, diff, lang=lang,
                        max_pages=limits["crawl_cap"])
    if total > len(shown):
        banner = ('<div style="max-width:900px;margin:1rem auto;padding:1rem;'
                  'border:2px solid #7c3aed;border-radius:12px;background:#f5f3ff;'
                  'font-family:inherit">'
                  f"<b>{i18n.t('report.limited.title', lang)}</b> "
                  + i18n.t("report.limited.body", lang,
                           shown=len(shown), total=total)
                  + "</div>")
        html = html.replace("</body>", banner + "</body>")
    return HTMLResponse(html)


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
              .filter(Issue.crawl_run_id == run.id).all())
    html = build_report(project, run, issues, diff_with_previous(db, run),
                        lang=lang_of(request),
                        max_pages=plan_limits(user)["crawl_cap"])
    out = f"/tmp/seo-agent-report-{pid}-{run.id}.pdf"
    if html_to_pdf(html, out):
        return FileResponse(out, media_type="application/pdf",
                            filename=f"seo-report-{run.id}.pdf")
    return HTMLResponse(html)  # fallback: printable HTML


@router.post("/projects/{pid}/edit")
def edit_project(request: Request, pid: int, db: Session = Depends(get_db),
                 name: str = Form(...), base_url: str = Form(...),
                 language: str = Form("ar"), country: str = Form("EG")):
    if not auth.current_user(request):
        return RedirectResponse("/login", status_code=303)
    project = owned_project(db, pid, request)
    if not project:
        return RedirectResponse("/?notice=not_found", status_code=303)
    project.name = name.strip() or project.name
    project.base_url = base_url.strip().rstrip("/") or project.base_url
    project.default_language = language
    project.country = country.upper()[:2]
    db.commit()
    return RedirectResponse(f"/projects/{pid}", status_code=303)


@router.post("/projects/{pid}/delete")
def delete_project(request: Request, pid: int, db: Session = Depends(get_db)):
    if not auth.current_user(request):
        return RedirectResponse("/login", status_code=303)
    project = owned_project(db, pid, request)
    if not project:
        return RedirectResponse("/?notice=not_found", status_code=303)
    from app.db.models import Connection, Task, Opportunity, GscQuery
    run_ids = [r.id for r in db.query(CrawlRun).filter_by(project_id=pid).all()]
    for model, col in ((Issue, Issue.crawl_run_id), (Page, Page.crawl_run_id)):
        if run_ids:
            db.query(model).filter(col.in_(run_ids)).delete(synchronize_session=False)
    db.query(CrawlRun).filter_by(project_id=pid).delete(synchronize_session=False)
    for model in (Connection, Task, Opportunity, GscQuery):
        db.query(model).filter_by(project_id=pid).delete(synchronize_session=False)
    db.delete(project)
    db.commit()
    return RedirectResponse("/?notice=deleted", status_code=303)


# ---- Admin: accounts dashboard (Ahmed, 2 Dec) ----
from app.db.models import User


@router.get("/admin", response_class=HTMLResponse)
def admin_page(request: Request, db: Session = Depends(get_db)):
    redir, admin = require_admin(request, db)
    if redir:
        return redir
    from app.main import templates
    from sqlalchemy import func
    users = db.query(User).order_by(User.id.desc()).all()
    counts = dict(db.query(Project.user_id, func.count(Project.id))
                  .group_by(Project.user_id).all())
    rows = [{"user": u, "projects": counts.get(u.id, 0)} for u in users]
    plan_counts = {k: 0 for k in PLANS}
    for u in users:
        plan_counts[u.plan if u.plan in PLANS else "free"] += 1
    lang = lang_of(request)

    def count_label(n: int) -> str:
        if lang == "ar":
            if n == 1:
                return i18n.t("admin.count.one", lang)
            if n == 2:
                return i18n.t("admin.count.two", lang)
            if 3 <= n <= 10:
                return f"{n} " + i18n.t("admin.count.few", lang)
            return f"{n} " + i18n.t("admin.count.many", lang)
        return f"{n} " + i18n.t("admin.count.one" if n == 1
                                else "admin.count.many", lang)
    count_labels = {k: count_label(v) for k, v in plan_counts.items()}
    return templates.TemplateResponse(
        request, "admin.html",
        ctx(request, db, rows=rows, plans=PLANS, plan_counts=plan_counts,
            count_labels=count_labels,
            admin_id=admin.id,
            page_title=i18n.t("admin.title", lang_of(request)),
            saved=request.query_params.get("saved")))


@router.post("/admin/users/{uid}/plan")
def admin_set_plan(request: Request, uid: int, plan: str = Form(...),
                   db: Session = Depends(get_db)):
    redir, admin = require_admin(request, db)
    if redir:
        return redir
    if uid == admin.id:
        return RedirectResponse("/admin?saved=self", status_code=303)
    user = db.get(User, uid)
    if user and plan in PLANS:
        user.plan = plan
        db.commit()
    return RedirectResponse("/admin?saved=1", status_code=303)


@router.post("/admin/users/{uid}/toggle")
def admin_toggle_user(request: Request, uid: int, db: Session = Depends(get_db)):
    redir, admin = require_admin(request, db)
    if redir:
        return redir
    user = db.get(User, uid)
    if user and user.id != admin.id:
        user.is_active = not user.is_active
        db.commit()
    return RedirectResponse("/admin?saved=1", status_code=303)


@router.post("/admin/users/{uid}/delete")
def admin_delete_user(request: Request, uid: int, db: Session = Depends(get_db)):
    redir, admin = require_admin(request, db)
    if redir:
        return redir
    if uid == admin.id:
        return RedirectResponse("/admin?saved=self", status_code=303)
    user = db.get(User, uid)
    if user:
        from app.db.models import Connection, Task, Opportunity, GscQuery
        for proj in db.query(Project).filter_by(user_id=uid).all():
            run_ids = [r.id for r in db.query(CrawlRun)
                       .filter_by(project_id=proj.id).all()]
            for model, col in ((Issue, Issue.crawl_run_id),
                               (Page, Page.crawl_run_id)):
                if run_ids:
                    db.query(model).filter(col.in_(run_ids)) \
                        .delete(synchronize_session=False)
            db.query(CrawlRun).filter_by(project_id=proj.id) \
                .delete(synchronize_session=False)
            for model in (Connection, Task, Opportunity, GscQuery):
                db.query(model).filter_by(project_id=proj.id) \
                    .delete(synchronize_session=False)
            db.delete(proj)
        db.delete(user)
        db.commit()
    return RedirectResponse("/admin?saved=deleted", status_code=303)

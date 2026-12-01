import threading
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
from . import auth

router = APIRouter()


def lang_of(request: Request) -> str:
    lang = request.cookies.get("sa_lang", get_settings().app_default_lang)
    return lang if lang in i18n.SUPPORTED else i18n.DEFAULT


def ctx(request: Request, **kw):
    lang = lang_of(request)
    base = {"request": request, "lang": lang, "rtl": i18n.is_rtl(lang),
            "t": lambda k, **a: i18n.t(k, lang, **a),
            "user": auth.current_user(request)}
    base.update(kw)
    return base


def require_user(request: Request):
    if not auth.current_user(request):
        return RedirectResponse("/login", status_code=303)
    return None


@router.get("/lang/{lang}")
def set_lang(lang: str, response: Response):
    resp = RedirectResponse(request_referrer_or_root(), status_code=303)
    if lang in i18n.SUPPORTED:
        resp.set_cookie("sa_lang", lang, max_age=365 * 86400)
    return resp


def request_referrer_or_root():
    return "/"


@router.get("/login", response_class=HTMLResponse)
def login_page(request: Request):
    from app.main import templates
    return templates.TemplateResponse(request, "login.html", ctx(request))


@router.post("/login")
def do_login(request: Request, response: Response,
             email: str = Form(...), password: str = Form(...)):
    if auth.check_credentials(email, password):
        resp = RedirectResponse("/", status_code=303)
        auth.login(resp, email)
        return resp
    return RedirectResponse("/login?err=1", status_code=303)


@router.get("/logout")
def do_logout(response: Response):
    resp = RedirectResponse("/login", status_code=303)
    auth.logout(resp)
    return resp


@router.get("/", response_class=HTMLResponse)
def projects_page(request: Request, db: Session = Depends(get_db)):
    redir = require_user(request)
    if redir:
        return redir
    from app.main import templates
    projects = db.query(Project).order_by(Project.id.desc()).all()
    return templates.TemplateResponse(request, "projects.html", ctx(request, projects=projects))


@router.post("/projects")
def create_project(request: Request, db: Session = Depends(get_db),
                   name: str = Form(...), base_url: str = Form(...),
                   platform: str = Form("auto"), language: str = Form("ar"),
                   country: str = Form("EG")):
    if not auth.current_user(request):
        return RedirectResponse("/login", status_code=303)
    if platform == "auto":
        try:
            platform = detect_platform(base_url)
        except Exception:
            platform = "generic"
    p = Project(name=name, base_url=base_url.rstrip("/"), platform=platform,
                default_language=language, country=country)
    db.add(p)
    db.commit()
    return RedirectResponse(f"/projects/{p.id}", status_code=303)


@router.get("/projects/{pid}", response_class=HTMLResponse)
def project_page(request: Request, pid: int, db: Session = Depends(get_db)):
    redir = require_user(request)
    if redir:
        return redir
    from app.main import templates
    project = db.get(Project, pid)
    if not project:
        return RedirectResponse("/", status_code=303)
    run = (db.query(CrawlRun).filter_by(project_id=pid)
           .order_by(CrawlRun.id.desc()).first())
    issues = []
    diff = {"new": [], "fixed": []}
    if run:
        rows = (db.query(Issue, Page).outerjoin(Page, Issue.page_id == Page.id)
                .filter(Issue.crawl_run_id == run.id).all())
        issues = rows
        diff = diff_with_previous(db, run)
    return templates.TemplateResponse(request, "project.html",
                                      ctx(request, project=project, run=run,
                                          issues=issues, diff=diff))


@router.post("/projects/{pid}/crawl")
def start_crawl(request: Request, pid: int, db: Session = Depends(get_db)):
    if not auth.current_user(request):
        return RedirectResponse("/login", status_code=303)
    project = db.get(Project, pid)
    if not project:
        return RedirectResponse("/", status_code=303)
    s = get_settings()

    def job():
        from app.db.session import SessionLocal
        session = SessionLocal()
        try:
            proj = session.get(Project, pid)
            run = run_crawl(session, proj, max_pages=s.max_crawl_pages,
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
    project = db.get(Project, pid)
    run = (db.query(CrawlRun).filter_by(project_id=pid, status="done")
           .order_by(CrawlRun.id.desc()).first())
    if not project or not run:
        return RedirectResponse(f"/projects/{pid}", status_code=303)
    issues = (db.query(Issue, Page).outerjoin(Page, Issue.page_id == Page.id)
              .filter(Issue.crawl_run_id == run.id).all())
    diff = diff_with_previous(db, run)
    return HTMLResponse(build_report(project, run, issues, diff, lang=lang_of(request)))


@router.get("/projects/{pid}/report.pdf")
def report_pdf(request: Request, pid: int, db: Session = Depends(get_db)):
    redir = require_user(request)
    if redir:
        return redir
    project = db.get(Project, pid)
    run = (db.query(CrawlRun).filter_by(project_id=pid, status="done")
           .order_by(CrawlRun.id.desc()).first())
    if not project or not run:
        return RedirectResponse(f"/projects/{pid}", status_code=303)
    issues = (db.query(Issue, Page).outerjoin(Page, Issue.page_id == Page.id)
              .filter(Issue.crawl_run_id == run.id).all())
    html = build_report(project, run, issues, diff_with_previous(db, run),
                        lang=lang_of(request))
    out = f"/tmp/seo-agent-report-{pid}-{run.id}.pdf"
    if html_to_pdf(html, out):
        return FileResponse(out, media_type="application/pdf",
                            filename=f"seo-report-{run.id}.pdf")
    return HTMLResponse(html)  # fallback: printable HTML

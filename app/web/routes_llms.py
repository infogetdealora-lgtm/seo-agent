"""llms.txt for a project (GEO plan, item 1).

Three routes: the page that previews the generated file, the file itself,
and an on-demand check of whether the site already publishes one.
Nothing here touches the report screens; this is a standalone service page
linked from the project page.
"""
from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, PlainTextResponse, RedirectResponse
from sqlalchemy.orm import Session

from app.db.session import get_db
from app.db.models import CrawlRun, Page
from app.core.geo import llms_txt
from app import i18n
from .routes import ctx, require_user, owned_project, lang_of

router = APIRouter()

CHECK_STATES = ("present", "missing", "error")


def _latest_run(db: Session, pid: int):
    return (db.query(CrawlRun)
            .filter_by(project_id=pid, status="done")
            .order_by(CrawlRun.id.desc()).first())


# Only the columns llms.txt actually reads (app/core/geo/llms_txt.py).
# The full row carries schema_json, shingles, extras, internal_links and
# redirect_chain: ~13 KB per page, so a 13k-page run pulled ~176 MB off
# Postgres to build one text file.
_LLMS_COLUMNS = (
    Page.id, Page.url, Page.final_url, Page.status_code, Page.title,
    Page.meta_description, Page.robots_meta, Page.word_count,
    Page.content_hash, Page.from_sitemap,
)


def _pages_of(db: Session, run) -> list:
    if not run:
        return []
    return (db.query(*_LLMS_COLUMNS)
            .filter(Page.crawl_run_id == run.id)
            .all())


def _file_lang(project) -> str:
    """The file is written in the site's own language, not the viewer's UI
    language: an Arabic store must not get an English llms.txt just because
    its owner switched the dashboard to English."""
    lang = (project.default_language or i18n.DEFAULT)
    return lang if lang in i18n.SUPPORTED else i18n.DEFAULT


def _render(request: Request, db: Session, project, run):
    lang = lang_of(request)
    pages = _pages_of(db, run)
    text = llms_txt.build(project, pages, _file_lang(project))
    st = llms_txt.stats(pages, project.base_url)
    state = request.query_params.get("check")
    return {
        "project": project,
        "run": run,
        "text": text,
        "st": st,
        "check": state if state in CHECK_STATES else None,
        "check_url": llms_txt.file_url(project.base_url),
        "check_bytes": request.query_params.get("b"),
        "blocked_bots": len(project.blocked_bots or []),
        "page_title": i18n.t("llms.title", lang),
    }


@router.get("/projects/{pid}/llms", response_class=HTMLResponse)
def llms_page(request: Request, pid: int, db: Session = Depends(get_db)):
    redir = require_user(request)
    if redir:
        return redir
    project = owned_project(db, pid, request)
    if not project:
        return RedirectResponse("/?notice=not_found", status_code=303)
    from app.main import templates
    return templates.TemplateResponse(
        request, "llms.html", ctx(request, db, **_render(request, db, project,
                                                         _latest_run(db, pid))))


@router.get("/projects/{pid}/llms.txt", response_class=PlainTextResponse)
def llms_file(request: Request, pid: int, db: Session = Depends(get_db)):
    """The generated file, ready to save and upload to the site root."""
    redir = require_user(request)
    if redir:
        return redir
    project = owned_project(db, pid, request)
    if not project:
        return PlainTextResponse("not found\n", status_code=404)
    pages = _pages_of(db, _latest_run(db, pid))
    text = llms_txt.build(project, pages, _file_lang(project))
    return PlainTextResponse(text, media_type="text/plain; charset=utf-8")


@router.post("/projects/{pid}/llms/check")
def llms_check(request: Request, pid: int, db: Session = Depends(get_db)):
    """Fetch the project's own /llms.txt and report present/missing/error."""
    redir = require_user(request)
    if redir:
        return redir
    project = owned_project(db, pid, request)
    if not project:
        return RedirectResponse("/?notice=not_found", status_code=303)
    result = llms_txt.check_live(project.base_url)
    return RedirectResponse(
        f"/projects/{pid}/llms?check={result['state']}&b={result.get('bytes', 0)}",
        status_code=303)

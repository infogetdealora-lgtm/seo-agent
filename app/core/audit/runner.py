"""Run all registered checks over a crawl run and store issues."""
from sqlalchemy.orm import Session
from app.db.models import Page, Issue, CrawlRun
from .base import Ctx, REGISTRY
from . import checks  # noqa: F401  (registers everything)
from app.config import get_settings


def run_audit(db: Session, run: CrawlRun, base_url: str) -> int:
    all_pages = db.query(Page).filter_by(crawl_run_id=run.id).all()
    ctx = Ctx(pages=[p for p in all_pages if p.status_code == 200],
              all_pages=all_pages, base_url=base_url, settings=get_settings())
    count = 0
    for check in REGISTRY.values():
        for issue in check.issues(ctx):
            db.add(Issue(crawl_run_id=run.id, page_id=issue.get("page_id"),
                         check_id=issue["check_id"], severity=issue["severity"],
                         details=issue.get("details")))
            count += 1
    db.commit()
    return count


def diff_with_previous(db: Session, run: CrawlRun) -> dict:
    """Re-crawl diff: which (check_id, url) pairs are new vs fixed."""
    prev = (db.query(CrawlRun)
            .filter(CrawlRun.project_id == run.project_id,
                    CrawlRun.id < run.id, CrawlRun.status == "done")
            .order_by(CrawlRun.id.desc()).first())
    if not prev:
        return {"new": [], "fixed": []}

    def keys(run_id):
        rows = (db.query(Issue, Page)
                .outerjoin(Page, Issue.page_id == Page.id)
                .filter(Issue.crawl_run_id == run_id).all())
        out = set()
        for issue, page in rows:
            url = (issue.details or {}).get("url") or (page.url if page else "")
            out.add((issue.check_id, url))
        return out

    cur, old = keys(run.id), keys(prev.id)
    return {"new": sorted(cur - old), "fixed": sorted(old - cur)}

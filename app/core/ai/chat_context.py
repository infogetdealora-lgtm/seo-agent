"""System prompt for the project chat: this project only (per-account isolation)."""
from sqlalchemy import func
from app.db.models import CrawlRun, Issue, ClientProfile


def build_system(db, project, lang: str) -> str:
    run = (db.query(CrawlRun).filter_by(project_id=project.id, status="done")
           .order_by(CrawlRun.id.desc()).first())
    lines = []
    if run:
        rows = (db.query(Issue.check_id, Issue.severity, func.count(Issue.id))
                .filter(Issue.crawl_run_id == run.id)
                .group_by(Issue.check_id, Issue.severity)
                .order_by(func.count(Issue.id).desc()).limit(10).all())
        lines = [f"- {c} ({sev}): {n}" for c, sev, n in rows]
    prof = db.query(ClientProfile).filter_by(project_id=project.id).first()
    prof_txt = ""
    if prof:
        prof_txt = (f"Markets: {', '.join(prof.markets or [])}. Industry: {prof.industry or '-'}. "
                    f"Competitors: {', '.join(prof.competitors or [])}.")
    reply = "Arabic" if lang == "ar" else "English"
    return (f"You are Zuhoor (ظهور), an SEO assistant for the site {project.base_url}. "
            f"Answer in {reply}, concisely, only about this site's SEO. "
            f"{prof_txt}\nLatest crawl top issues:\n" + ("\n".join(lines) or "- no completed crawl yet"))

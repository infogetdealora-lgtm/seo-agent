"""System prompt for the project chat: this project only (per-account isolation)."""
import re

from sqlalchemy import func
from app.db.models import CrawlRun, Issue, ClientProfile


_ARABIC = re.compile(r"[\u0600-\u06FF]")
_LATIN = re.compile(r"[A-Za-z]")


def answer_lang(text: str, ui_lang: str = "ar") -> str:
    """The question's language decides the answer's language.

    Measured on the live build 2026-12-06: three Arabic questions from the
    project chat came back in English, because the reply language followed the
    UI setting instead of the words the person typed (parent, 2026-12-06).
    An Arabic letter anywhere in the question wins: «إيه مشكلة
    trust_reputation_missing؟» is an Arabic question that quotes an English id.
    """
    text = text or ""
    if _ARABIC.search(text):
        return "ar"
    if _LATIN.search(text):
        return "en"
    return "ar" if ui_lang == "ar" else "en"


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
            f"Answer in {reply}. The scope is this site's SEO: anything about its search "
            f"visibility, its pages, its numbers, or what to do next — including the open "
            f"questions the app itself suggests, such as 'what do I start with this week?'. "
            f"If a question has nothing to do with this site's SEO, say so in one sentence and "
            f"offer the nearest SEO thing you can help with. "
            f"For a quick question keep it conversational: at most three short sentences, under 60 words. "
            f"When the answer is an analysis, a report, or a list of steps, give every detail it needs and never cut it short. "
            f"{prof_txt}\nLatest crawl top issues:\n" + ("\n".join(lines) or "- no completed crawl yet"))


def local_answer(db, project, lang: str) -> str:
    """A real answer with no provider call: the project's own top issues and
    their fix text, straight from the last finished crawl. Used when the
    provider times out, so a slow model never leaves the person with a
    generic error (Fathi, 2026-12-05)."""
    ar = lang != "en"
    run = (db.query(CrawlRun).filter_by(project_id=project.id, status="done")
           .order_by(CrawlRun.id.desc()).first())
    head = ("الموديل ما ردّش في الوقت المسموح، فدي إجابة سريعة من بيانات فحصك:"
            if ar else
            "The model did not answer in time, so here is a quick answer from your own scan:")
    if not run:
        body = ("لا يوجد فحص كامل على المشروع بعد. ابدأ بفحص الموقع، ثم سأخبرك بأهم المشاكل بالأرقام."
                if ar else
                "There is no finished scan on this project yet. Run a scan and I will give you the top issues with numbers.")
        return head + "\n" + body
    from app.core.audit.base import REGISTRY
    rows = (db.query(Issue.check_id, func.count(Issue.id).label("n"))
            .filter(Issue.crawl_run_id == run.id)
            .group_by(Issue.check_id).order_by(func.count(Issue.id).desc()).limit(3).all())
    lines = []
    for i, (check_id, n) in enumerate(rows, 1):
        c = REGISTRY.get(check_id)
        title = (getattr(c, "title_ar", check_id) if ar else getattr(c, "title_en", check_id))
        fix = (getattr(c, "fix_ar", "") if ar else getattr(c, "fix_en", ""))
        if ar:
            lines.append(f"{i}. {title} — {n} صفحة. {fix}")
        else:
            lines.append(f"{i}. {title} — {n} pages. {fix}")
    if not lines:
        lines = ["لا توجد مشاكل مسجّلة في آخر فحص." if ar else "No issues recorded in the last scan."]
    return head + "\n" + "\n".join(lines)

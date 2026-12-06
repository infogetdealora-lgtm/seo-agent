"""Floating assistant: one chat drawer on every page, scoped to the account.

The project the assistant answers about is resolved here, on the server, from
the session cookie the project pages set and from the account's own projects.
A project id in the request body, the query string or a cookie pointing at
someone else's project is never used (tests/test_floating_chat.py holds that
line), so two accounts on one browser cannot see each other's data.

Nothing in this module spends money: it only calls the account's own AI key.
"""
from datetime import datetime

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from sqlalchemy import func
from sqlalchemy.orm import Session

from app import i18n
from app.db.models import CrawlRun, Issue, Project
from app.web import auth
from app.web.routes import get_db, lang_of, require_user
from app.web.routes_ai import _active_key, _msg, answer_chat, account_keys, sse_answer
from app.core.ai.chat_context import answer_lang, build_system

router = APIRouter()

# The project page sets this so the drawer knows which project the person is
# looking at. It is a hint only: it is re-checked against the account on every
# read, and a value that is not the caller's own project is dropped.
PID_COOKIE = "sa_pid"


def session_project(db, request):
    """The project this chat answers about — derived on the server only."""
    user = auth.current_user_obj(request, db)
    if not user:
        return None
    hint = (request.cookies.get(PID_COOKIE) or "").strip()
    if hint.isdigit():
        p = db.get(Project, int(hint))
        if p and p.user_id == user.id:
            return p
    return (db.query(Project).filter(Project.user_id == user.id)
            .order_by(Project.id.desc()).first())


def _top_issues(db, project, limit=3):
    """The issue families of this project's last finished crawl, biggest
    first. Only this project's run: a second account's checks never appear."""
    run = (db.query(CrawlRun).filter_by(project_id=project.id, status="done")
           .order_by(CrawlRun.id.desc()).first())
    if not run:
        return None, []
    rows = (db.query(Issue.check_id, Issue.severity, func.count(Issue.id).label("n"))
            .filter(Issue.crawl_run_id == run.id)
            .group_by(Issue.check_id, Issue.severity)
            .order_by(func.count(Issue.id).desc()).limit(limit).all())
    from app.core.audit.base import REGISTRY
    out = []
    for check_id, severity, n in rows:
        c = REGISTRY.get(check_id)
        out.append({"check_id": check_id, "severity": severity, "count": int(n),
                    "title_ar": getattr(c, "title_ar", check_id),
                    "title_en": getattr(c, "title_en", check_id)})
    return run, out


def _suggestions(db, project, lang, issues, run):
    """Prompts built from this project's own crawl results, not a fixed menu."""
    ar = lang == "ar"
    out = []
    for it in issues:
        title = it["title_ar"] if ar else it["title_en"]
        if ar:
            out.append({"label": f"{title} — {it['count']}",
                        "prompt": f"إزاي أصلّح مشكلة «{title}» اللي ظاهرة في {it['count']} صفحة؟"})
        else:
            out.append({"label": f"{title} — {it['count']}",
                        "prompt": f"How do I fix \"{title}\" on the {it['count']} pages where it appears?"})
    if run:
        if ar:
            out.append({"label": "ابدأ بإيه الأسبوع ده؟",
                        "prompt": "إيه أهم 3 حاجات أصلّحها الأسبوع ده على موقعي؟"})
            out.append({"label": f"خطة للـ{run.pages_count} صفحة",
                        "prompt": f"اعمللي خطة أسبوع لموقعي ({project.base_url}) على {run.pages_count} صفحة."})
        else:
            out.append({"label": "What first this week?",
                        "prompt": "What are the top 3 things to fix on my site this week?"})
            out.append({"label": f"Plan for {run.pages_count} pages",
                        "prompt": f"Give me a one-week plan for my site ({project.base_url}) across {run.pages_count} pages."})
    else:
        if ar:
            out.append({"label": "أبدأ منين؟", "prompt": "أبدأ منين في موقعي؟ إيه أول حاجة أعملها؟"})
        else:
            out.append({"label": "Where do I start?",
                        "prompt": "Where do I start on my site? What is the first thing to do?"})
    return out[:4]


@router.get("/chat/context")
def chat_context(request: Request, db: Session = Depends(get_db)):
    """What the drawer shows when it opens: the project, its own scan totals,
    and prompts built from its own issues. GET, no writes, no provider call."""
    lang = lang_of(request)
    user = auth.current_user_obj(request, db)
    if not user:
        return JSONResponse({"ok": False, "code": "no_user",
                             "message": i18n.t("ai.err.no_key", lang)}, status_code=401)
    project = session_project(db, request)
    out = {"ok": True, "lang": lang, "has_key": bool(_active_key(db, user)),
           "has_project": bool(project)}
    if not project:
        out["message"] = i18n.t("fc.no_project", lang)
        out["suggestions"] = []
        return JSONResponse(out)
    run, issues = _top_issues(db, project)
    total = 0
    if run:
        total = int(db.query(func.count(Issue.id))
                    .filter(Issue.crawl_run_id == run.id).scalar() or 0)
    out["project"] = {"id": project.id, "name": project.name,
                      "base_url": project.base_url}
    out["scan"] = ({"pages": int(run.pages_count or 0), "issues": total,
                    "when": (run.finished_at.isoformat()
                             if isinstance(run.finished_at, datetime) else None)}
                   if run else None)
    out["issues"] = issues
    out["suggestions"] = _suggestions(db, project, lang, issues, run)
    return JSONResponse(out)


@router.post("/chat/stream")
async def floating_chat_stream(request: Request, db: Session = Depends(get_db)):
    """The drawer's send, token by token — same answer, same project rules.

    It used to wait for the whole reply and give up after 25s, so a detailed
    question showed «Thinking...» and then «The assistant took too long» with
    zero tokens (Fathi, 17:31:08 -> 17:31:43 on dec660c2). The provider was
    slow to its first token, not broken; streaming shows the answer while it
    is written instead of hiding it behind a clock.
    """
    lang = lang_of(request)
    if require_user(request):
        return JSONResponse({"ok": False, "code": "no_key",
                             "message": _msg("no_key", lang)}, status_code=401)
    project = session_project(db, request)
    if not project:
        return JSONResponse({"ok": False, "code": "no_project",
                             "message": i18n.t("fc.no_project", lang),
                             "cta": {"href": "/", "label": i18n.t("fc.no_project_cta", lang)}})
    try:
        body = await request.json()
    except Exception:
        body = {}
    if not isinstance(body, dict):
        body = {}
    text = body.get("message")
    if not isinstance(text, str) or not text.strip():
        return JSONResponse({"ok": False, "code": "error",
                             "message": _msg("error", lang)}, status_code=400)
    if body.get("lang") in ("ar", "en"):
        lang = body["lang"]
    msgs = []
    hist = body.get("history")
    for m in (hist[-10:] if isinstance(hist, list) else []):
        if (isinstance(m, dict) and m.get("role") in ("user", "assistant")
                and isinstance(m.get("content"), str)):
            msgs.append({"role": m["role"], "content": m["content"][:2000]})
    msgs.append({"role": "user", "content": text.strip()[:2000]})
    user = auth.current_user_obj(request, db)
    if not user:
        return JSONResponse({"ok": False, "code": "no_user",
                             "message": _msg("no_key", lang)}, status_code=401)
    keys = account_keys(db, user)
    if not keys:
        return JSONResponse({"ok": False, "code": "no_key",
                             "message": _msg("no_key", lang)})
    lang = answer_lang(text, lang)      # the question, not the UI setting
    return sse_answer(db, project, lang, msgs, keys, build_system(db, project, lang),
                      user=user)


@router.post("/chat/send")
async def floating_chat_send(request: Request, db: Session = Depends(get_db)):
    """The drawer's send. No project id anywhere in the request."""
    lang = lang_of(request)
    if require_user(request):
        return JSONResponse({"ok": False, "code": "no_key",
                             "message": _msg("no_key", lang)}, status_code=401)
    project = session_project(db, request)
    if not project:
        # A clear sentence and a way out, not the generic provider error
        # (Ahmed, 2026-12-05: «رسالة واضحة لو مفيش مشروع»).
        return JSONResponse({"ok": False, "code": "no_project",
                             "message": i18n.t("fc.no_project", lang),
                             "cta": {"href": "/", "label": i18n.t("fc.no_project_cta", lang)}})
    return await answer_chat(db, request, project, lang, "/chat/send")

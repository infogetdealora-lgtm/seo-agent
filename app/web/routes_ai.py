"""BYOK AI settings + project chat. Keys are per user, encrypted, write-only."""
import datetime as dt
import re
from fastapi import APIRouter, Request, Depends, Form
from fastapi.responses import HTMLResponse, RedirectResponse, JSONResponse
from sqlalchemy.orm import Session
from app.db.session import get_db
from app.db.models import UserAiKey
from app.core.crypto import encrypt_secret, decrypt_secret
from app.core.errors import safe_error
from app.core.ai import providers as P
from app.core.ai.llm import LLMError, LLMBalanceExhausted
from app.core.ai.chat_context import build_system
from app import i18n
from app.web import auth
from .routes import ctx, require_user, owned_project, lang_of

router = APIRouter()
_MODEL_RE = re.compile(r"^[A-Za-z0-9._:/-]{1,80}$")
_MAX_MSG = 2000


def _user(request, db):
    return auth.current_user_obj(request, db)


def _msg(code: str, lang: str) -> str:
    return i18n.t(f"ai.err.{code}", lang)


@router.get("/settings/ai", response_class=HTMLResponse)
def ai_settings(request: Request, db: Session = Depends(get_db)):
    redir = require_user(request)
    if redir:
        return redir
    user = _user(request, db)
    keys = db.query(UserAiKey).filter_by(user_id=user.id).all()
    from app.main import templates
    return templates.TemplateResponse(request, "settings_ai.html", ctx(
        request, db, keys=[{"provider": k.provider, "last4": k.last4, "model": k.model} for k in keys],
        providers=P.PROVIDERS, saved=request.query_params.get("saved"),
        err=request.query_params.get("err") if request.query_params.get("err") in
        ("invalid_key", "unsupported_provider", "balance", "bad_model", "error") else None,
        page_title=i18n.t("ai.settings.title", lang_of(request))))


@router.post("/settings/ai/key")
def ai_save_key(request: Request, db: Session = Depends(get_db),
                provider: str = Form(""), api_key: str = Form(""), model: str = Form("")):
    redir = require_user(request)
    if redir:
        return redir
    user = _user(request, db)
    if provider not in P.PROVIDERS:
        return RedirectResponse("/settings/ai?err=unsupported_provider", status_code=303)
    api_key = api_key.strip()
    model = model.strip()
    if not 8 <= len(api_key) <= 400 or any(ch.isspace() for ch in api_key):
        return RedirectResponse("/settings/ai?err=invalid_key", status_code=303)
    if model and not _MODEL_RE.fullmatch(model):
        return RedirectResponse("/settings/ai?err=bad_model", status_code=303)
    enc = encrypt_secret(api_key)
    if not enc:  # no ENCRYPTION_KEY configured: never store a key in clear
        safe_error(RuntimeError("encryption key missing"), "ai key save")
        return RedirectResponse("/settings/ai?err=error", status_code=303)
    row = db.query(UserAiKey).filter_by(user_id=user.id, provider=provider).first()
    if not row:
        row = UserAiKey(user_id=user.id, provider=provider)
        db.add(row)
    row.encrypted_key, row.last4, row.model = enc, api_key[-4:], model
    row.last_ok_at = None
    db.commit()
    return RedirectResponse("/settings/ai?saved=1", status_code=303)


def _active_key(db, user):
    """Most recently saved key (one active provider per user is enough for chat)."""
    return (db.query(UserAiKey).filter_by(user_id=user.id)
            .order_by(UserAiKey.id.desc()).first())


@router.post("/settings/ai/test")
def ai_test(request: Request, db: Session = Depends(get_db)):
    if require_user(request):
        return JSONResponse({"ok": False, "code": "no_key"}, status_code=401)
    user = _user(request, db)
    row = _active_key(db, user)
    if not row:
        return JSONResponse({"ok": False, "code": "no_key"})
    try:
        P.chat(row.provider, decrypt_secret(row.encrypted_key), row.model, "Reply with: ok",
               [{"role": "user", "content": "ping"}])
    except P.LLMInvalidKey:
        return JSONResponse({"ok": False, "code": "invalid_key"})
    except LLMBalanceExhausted:
        return JSONResponse({"ok": False, "code": "balance"})
    except P.LLMRateLimit:
        return JSONResponse({"ok": False, "code": "rate_limit"})
    except Exception as e:
        safe_error(e, "ai key test")
        return JSONResponse({"ok": False, "code": "error"})
    row.last_ok_at = dt.datetime.utcnow()
    db.commit()
    return JSONResponse({"ok": True})


@router.post("/settings/ai/delete")
def ai_delete(request: Request, db: Session = Depends(get_db), provider: str = Form("")):
    redir = require_user(request)
    if redir:
        return redir
    user = _user(request, db)
    q = db.query(UserAiKey).filter_by(user_id=user.id)
    if provider in P.PROVIDERS:
        q = q.filter_by(provider=provider)
    q.delete()
    db.commit()
    return RedirectResponse("/settings/ai?saved=deleted", status_code=303)


@router.get("/projects/{pid}/chat", response_class=HTMLResponse)
def chat_page(request: Request, pid: int, db: Session = Depends(get_db)):
    redir = require_user(request)
    if redir:
        return redir
    project = owned_project(db, pid, request)
    if not project:
        return RedirectResponse("/?notice=not_found", status_code=303)
    user = _user(request, db)
    from app.main import templates
    return templates.TemplateResponse(request, "chat.html", ctx(
        request, db, project=project, has_key=bool(_active_key(db, user)),
        page_title=i18n.t("ai.chat.title", lang_of(request))))


@router.post("/projects/{pid}/chat/send")
async def chat_send(request: Request, pid: int, db: Session = Depends(get_db)):
    lang = lang_of(request)

    def fail(code, status=200):
        return JSONResponse({"ok": False, "code": code, "message": _msg(code, lang)},
                            status_code=status)

    if require_user(request):
        return fail("no_key", 401)
    project = owned_project(db, pid, request)  # per-account isolation
    if not project:
        return fail("error", 404)
    try:
        body = await request.json()
    except Exception:
        return fail("error", 400)
    if not isinstance(body, dict):
        return fail("error", 400)
    text = body.get("message")
    if not isinstance(text, str) or not text.strip():
        return fail("error", 400)
    if body.get("lang") in ("ar", "en"):
        lang = body["lang"]
    msgs = []
    for m in (body.get("history") or [])[-10:] if isinstance(body.get("history"), list) else []:
        if isinstance(m, dict) and m.get("role") in ("user", "assistant") and isinstance(m.get("content"), str):
            msgs.append({"role": m["role"], "content": m["content"][:_MAX_MSG]})
    msgs.append({"role": "user", "content": text.strip()[:_MAX_MSG]})
    user = _user(request, db)
    row = _active_key(db, user)
    if not row:
        return fail("no_key")
    try:
        reply = P.chat(row.provider, decrypt_secret(row.encrypted_key), row.model,
                       build_system(db, project, lang), msgs)
    except P.LLMInvalidKey:
        return fail("invalid_key")
    except LLMBalanceExhausted:
        return fail("balance")
    except P.LLMRateLimit:
        return fail("rate_limit")
    except Exception as e:
        safe_error(e, "ai chat")
        return fail("error")
    return JSONResponse({"ok": True, "reply": reply})

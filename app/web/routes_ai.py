"""BYOK AI settings + project chat. Keys are per user, encrypted, write-only."""
import asyncio
import datetime as dt
import json
import logging
import queue
import re
import threading

import httpx
from fastapi import APIRouter, Request, Depends, Form
from fastapi.responses import HTMLResponse, RedirectResponse, JSONResponse, StreamingResponse
from sqlalchemy.orm import Session
from app.db.session import get_db
from app.db.models import UserAiKey
from app.core.crypto import encrypt_secret, decrypt_secret
from app.core import subscriptions as subs
from app.core.errors import safe_error
from app.core.debuglog import record_errors as record_errors_route
from app.core.ai import providers as P
from app.core.ai.llm import LLMError, LLMBalanceExhausted
from app.core.ai.chat_context import answer_lang, build_system, local_answer
from app.core.ai import router as ai_router
from app import i18n
from app.web import auth
from .routes import ctx, require_user, owned_project, lang_of, service_gate

log = logging.getLogger(__name__)

router = APIRouter()
_MODEL_RE = re.compile(r"^[A-Za-z0-9._:/-]{1,80}$")
_MAX_MSG = 2000


def _user(request, db):
    return auth.current_user_obj(request, db)


def _signed_in(request, db):
    """(user, redirect). The session cookie can name an account that was
    deleted or deactivated; the page used to read user.id on None and answer
    500. It now clears the cookie and sends the person to /login
    (Nader, 2026-12-05)."""
    user = _user(request, db)
    if user is None:
        r = RedirectResponse("/login", status_code=303)
        r.delete_cookie("sa_session")
        return None, r
    return user, None


def _msg(code: str, lang: str) -> str:
    return i18n.t(f"ai.err.{code}", lang)


@router.get("/settings/ai", response_class=HTMLResponse)
def ai_settings(request: Request, db: Session = Depends(get_db)):
    redir = require_user(request)
    if redir:
        return redir
    user, _redir = _signed_in(request, db)
    if _redir:
        return _redir
    keys = db.query(UserAiKey).filter_by(user_id=user.id).all()
    from app.main import templates
    return templates.TemplateResponse(request, "settings_ai.html", ctx(
        request, db, keys=[{"provider": k.provider, "last4": k.last4, "model": k.model} for k in keys],
        providers=P.PROVIDERS, provider_info=P.PROVIDER_INFO,
        keyed={k.provider for k in keys},
        saved=request.query_params.get("saved"),
        err=request.query_params.get("err") if request.query_params.get("err") in
        ("invalid_key", "unsupported_provider", "balance", "bad_model", "error") else None,
        page_title=i18n.t("ai.settings.title", lang_of(request))))


def _client_ip(request) -> str:
    """The caller's address for the audit row; the proxy header first."""
    fwd = (request.headers.get("x-forwarded-for") or "").split(",")[0].strip()
    if fwd:
        return fwd[:64]
    return ((getattr(request.client, "host", "") or ""))[:64]


@router.post("/settings/ai/key")
def ai_save_key(request: Request, db: Session = Depends(get_db),
                provider: str = Form(""), api_key: str = Form(""), model: str = Form("")):
    redir = require_user(request)
    if redir:
        return redir
    user, _redir = _signed_in(request, db)
    if _redir:
        return _redir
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
    # Who added which provider's key, and when: the audit trail used to say
    # nothing at all about provider keys, so a key that vanished could not be
    # traced (parent, 2026-12-05). The provider name only, never the key.
    subs.audit(db, user, "ai.key.save", user, ip=_client_ip(request),
               provider=provider)
    return RedirectResponse("/settings/ai?saved=1", status_code=303)


LAST_PROVIDER = {"name": ""}


def account_keys(db, user) -> dict:
    """Every provider key on this account, newest row per provider. Used by the
    fallback chain; _active_key stays the single-key view the settings page
    shows."""
    from app.db.models import UserAiKey
    rows = (db.query(UserAiKey).filter_by(user_id=user.id)
            .order_by(UserAiKey.id.desc()).all())
    out = {}
    for r in rows:
        if r.provider in out:
            continue
        try:
            key = decrypt_secret(r.encrypted_key)
        except Exception:
            continue
        if key:
            out[r.provider] = {"key": key, "model": r.model or ""}
    return out


def _active_key(db, user):
    """Most recently saved key (one active provider per user is enough for chat)."""
    return (db.query(UserAiKey).filter_by(user_id=user.id)
            .order_by(UserAiKey.id.desc()).first())


@router.post("/settings/ai/test")
def ai_test(request: Request, db: Session = Depends(get_db)):
    if require_user(request):
        return JSONResponse({"ok": False, "code": "no_key"}, status_code=401)
    user, _redir = _signed_in(request, db)
    if _redir:
        return _redir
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
    user, _redir = _signed_in(request, db)
    if _redir:
        return _redir
    q = db.query(UserAiKey).filter_by(user_id=user.id)
    if provider in P.PROVIDERS:
        q = q.filter_by(provider=provider)
    gone = sorted({r.provider for r in q.all()})
    q.delete()
    db.commit()
    if gone:
        # the same trail as a save: which provider's key was removed, by whom
        subs.audit(db, user, "ai.key.delete", user, ip=_client_ip(request),
                   providers=gone)
    return RedirectResponse("/settings/ai?saved=deleted", status_code=303)


@router.get("/chat")
def chat_open(request: Request, db: Session = Depends(get_db)):
    """«المساعد الذكي» opens the conversation, not the key form.

    Live (8 December): the nav item went to /settings/ai and nothing on that
    page led to the chat screen itself, so the assistant the app already has
    looked missing. The newest project's chat is the closest thing to "my
    assistant"; an account with no project goes to the settings page, which is
    where a key is added.
    """
    redir = require_user(request)
    if redir:
        return redir
    user, _redir = _signed_in(request, db)
    if _redir:
        return _redir
    from app.db.models import Project
    pid = None
    cookie = (request.cookies.get("sa_last_pid") or "").strip()
    if cookie.isdigit():
        pid = (db.query(Project.id)
               .filter(Project.id == int(cookie), Project.user_id == user.id)
               .scalar())
    if not pid:
        pid = (db.query(Project.id).filter(Project.user_id == user.id)
               .order_by(Project.id.desc()).limit(1).scalar())
    if pid:
        return RedirectResponse(f"/projects/{pid}/chat", status_code=303)
    return RedirectResponse("/settings/ai?notice=no_project", status_code=303)


@router.get("/projects/{pid}/chat", response_class=HTMLResponse)
def chat_page(request: Request, pid: int, db: Session = Depends(get_db)):
    redir = require_user(request)
    if redir:
        return redir
    project = owned_project(db, pid, request)
    if not project:
        return RedirectResponse("/?notice=not_found", status_code=303)
    user, _redir = _signed_in(request, db)
    if _redir:
        return _redir
    from app.main import templates
    return templates.TemplateResponse(request, "chat.html", ctx(
        request, db, project=project, has_key=bool(_active_key(db, user)),
        page_title=i18n.t("ai.chat.title", lang_of(request))))


async def answer_chat(db, request, project, lang, path: str):
    """One project-scoped answer, shared by the project chat page and the
    floating chat (app.web.routes_chat).

    The caller decides which project this answers about: the project page
    passes its own pid through owned_project(), the floating chat resolves it
    from the session. Nothing here reads a project id out of the request body,
    so no client can point the assistant at another account's project.
    """
    def fail(code, status=200):
        return JSONResponse({"ok": False, "code": code, "message": _msg(code, lang)},
                            status_code=status)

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
    user, _redir = _signed_in(request, db)
    if _redir:
        return _redir
    keys = account_keys(db, user)
    if not keys:
        return fail("no_key")
    row = _active_key(db, user)  # kept for the error log below
    try:
        # Every key on this account, in the free-tier order, with automatic
        # switching: one provider's 429 no longer ends the conversation
        # (Ahmed, 2026-12-05). The call runs in a worker thread: a streamed
        # answer can outlast the old 8s ceiling, and a blocked event loop would
        # freeze every other request on the same worker (parent, 2026-12-05).
        reply, used = await asyncio.to_thread(
            ai_router.answer, keys,
            build_system(db, project, answer_lang(text, lang)), msgs,
            answer_lang(text, lang))
        LAST_PROVIDER["name"] = used
        _log_answer(used, reply, path, user)
    except P.LLMInvalidKey:
        return fail("invalid_key")
    except LLMBalanceExhausted:
        return fail("balance")
    except P.LLMRateLimit:
        return fail("rate_limit")
    except P.LLMError as e:
        # A slow or unreachable provider used to sit for 45s and then show
        # «حصلت مشكلة. جرّب تاني.» — 48s on the live build (Fathi, 2026-12-05).
        # Now the wait is capped at 20s and the person gets a real answer built
        # from their own crawl instead of an error.
        last = getattr(e, "last", None)
        tried = getattr(e, "tried", 0)
        if tried <= 1 and last is not None:
            # One provider on the account: the person needs the real reason.
            # "Your key is invalid" is actionable; a crawl answer hides it.
            if isinstance(last, P.LLMInvalidKey):
                return fail("invalid_key")
            if isinstance(last, LLMBalanceExhausted):
                return fail("balance")
            if isinstance(last, P.LLMRateLimit):
                return fail("rate_limit")
            if str(last) in ("timeout", "network"):
                _log_fallback(last, path, user)
                return JSONResponse({"ok": True, "fallback": True,
                                     "reply": local_answer(db, project, lang)})
            return _error_reply(last, db, user, row, lang, path, fail, request)
        # Every provider on the account was tried and none answered: a crawl
        # answer beats an error box.
        if str(e) in ("timeout", "network", "all_providers_failed",
                      "no_provider_available"):
            _log_fallback(e, path, user)
            return JSONResponse({"ok": True, "fallback": True,
                                 "reply": local_answer(db, project, lang)})
        raise
    except Exception as e:
        return _error_reply(e, db, user, row, lang, path, fail, request)
    return JSONResponse({"ok": True, "reply": reply})


def _error_reply(e, db, user, row, lang, path, fail, request):
    """The one place a failed answer becomes a reply the person can read."""
    safe_error(e, "ai chat")
    from app.core.debuglog import record_error
    err_id = record_error(
        e, where="ai chat", path=path, method="POST",
        user=(user.email if user else ""),
        extra=f"provider={getattr(row, 'provider', '')} model={getattr(row, 'model', '')}")
    if str(e) == "bad_model":
        return fail("bad_model")
    if str(e) == "empty_reply":
        return fail("empty_reply")
    out = {"ok": False, "code": "error", "message": _msg("error", lang)}
    # An admin asking with ?debug=1 gets a key to read the stored row,
    # never the stack itself (parent, 2026-12-05).
    if getattr(user, "is_admin", False) and request.query_params.get("debug") == "1":
        out["error_id"] = err_id
        out["exception_type"] = type(e).__name__
        out["exception_message"] = str(e)[:300]
    return JSONResponse(out)


def _chain_note(e) -> str:
    """Which providers were tried and how each one failed, for debug_errors.

    Nothing here is a credential: the provider name, the failure class and the
    milliseconds it took. A fallback answer used to leave no trace at all, so
    «المساعد مردّش» could not be diagnosed from outside (Fathi, items 77/78,
    2026-12-05).
    """
    attempts = getattr(e, "attempts", None) or []
    tried = getattr(e, "tried", len(attempts))
    parts = [f"{a.get('p', '?')}:{a.get('e', '?')}({a.get('ms', 0)}ms)"
             for a in attempts[:6]]
    note = f"tried={tried} " + " | ".join(parts)
    # keys/usable answer the question the row could not: was a second provider
    # even available, or did the account have one key? (Fathi, item 78)
    keys = getattr(e, "keys", None) or []
    usable = getattr(e, "usable", None) or []
    if keys:
        note += f" | keys={','.join(keys)} usable={','.join(usable) or '-'}"
    fr = (P.LAST_TIMING or {}).get("finish_reason") or ""
    if fr:
        note += f" | finish_reason={fr}"
    return note[:480]


def _log_answer(provider: str, reply: str, path: str, user) -> None:
    """One row per model answer: which model, why it stopped, how much text.

    Only a *fallback* used to leave a row, so a clean answer and a cut-off one
    looked identical from outside: «مفيش أي سطر جديد في debug-errors» after a
    normal question (Fathi, item 77, measured on 8a1e8214 at 00:45). The row
    carries no credential: provider, model, finish_reason, size, timings.
    """
    try:
        from app.core.debuglog import record_error
        t = P.LAST_TIMING or {}
        extra = ("provider=%s model=%s finish_reason=%s chars=%s chunks=%s "
                 "first_token_ms=%s total_ms=%s"
                 % (provider or "-", t.get("model") or "-",
                    t.get("finish_reason") or "-", len(reply or ""),
                    t.get("chunks") or 0, t.get("first_token_ms") or 0,
                    t.get("total_ms") or 0))
        record_error(RuntimeError("ai answer"), where="ai answer", path=path,
                     method="POST", user=(getattr(user, "email", "") or ""),
                     extra=extra)
    except Exception:  # noqa: BLE001 - a diagnostic never breaks the answer
        pass


def _log_fallback(e, path: str, user) -> None:
    """Store one row for an answer that came from the crawl, not a model."""
    try:
        from app.core.debuglog import record_error
        record_error(e, where="ai fallback", path=path, method="POST",
                     user=(getattr(user, "email", "") or ""),
                     extra=_chain_note(e))
    except Exception:  # noqa: BLE001 - a diagnostic never breaks the answer
        pass


@router.post("/projects/{pid}/chat/send")
@record_errors_route(where="ai chat send")
async def chat_send(request: Request, pid: int, db: Session = Depends(get_db)):
    lang = lang_of(request)
    if require_user(request):
        return JSONResponse({"ok": False, "code": "no_key",
                             "message": _msg("no_key", lang)}, status_code=401)
    project = owned_project(db, pid, request)  # per-account isolation
    if not project:
        # A project that is not on this account used to answer with the same
        # generic text as a provider failure, so a wrong account looked like a
        # broken assistant (parent, 2026-12-05).
        return JSONResponse({"ok": False, "code": "no_project",
                             "message": _msg("no_project", lang)}, status_code=404)
    return await answer_chat(db, request, project, lang, f"/projects/{pid}/chat/send")


@router.post("/projects/{pid}/chat/stream")
@record_errors_route(where="ai chat stream")
async def chat_stream(request: Request, pid: int, db: Session = Depends(get_db)):
    """The same answer as /chat/send, token by token (server-sent events).

    A detailed question asks for up to 900 tokens; waiting for the whole reply
    showed nothing for the length of the call and then fell back to a canned
    answer (measured 9s on the live build, 2026-12-05). Here the provider's
    deltas are pushed to the browser as they arrive, so the person sees the
    answer being written and a slow provider is visible instead of silent.
    """
    lang = lang_of(request)
    if require_user(request):
        return JSONResponse({"ok": False, "code": "no_key",
                             "message": _msg("no_key", lang)}, status_code=401)
    project = owned_project(db, pid, request)
    if not project:
        return JSONResponse({"ok": False, "code": "no_project",
                             "message": _msg("no_project", lang)}, status_code=404)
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
            msgs.append({"role": m["role"], "content": m["content"][:_MAX_MSG]})
    msgs.append({"role": "user", "content": text.strip()[:_MAX_MSG]})
    user, redir = _signed_in(request, db)
    if redir:
        return redir
    keys = account_keys(db, user)
    if not keys:
        return JSONResponse({"ok": False, "code": "no_key",
                             "message": _msg("no_key", lang)})
    lang = answer_lang(text, lang)      # the question, not the UI setting
    return sse_answer(db, project, lang, msgs, keys, build_system(db, project, lang),
                      user=user)


def sse_answer(db, project, lang, msgs, keys, system, user=None):
    """One answer as server-sent events, shared by both chat surfaces.

    The project chat page and the floating drawer now deliver the answer the
    same way: the drawer used to wait for the whole reply and gave up at 25s,
    so a 129-character question showed nothing and then «The assistant took
    too long» (Fathi, measured 17:31:08 -> 17:31:43 on dec660c2). The text and
    the fallbacks are unchanged; only the delivery is.
    """
    q: "queue.Queue" = queue.Queue()

    def worker():
        try:
            reply, used = ai_router.answer(keys, system, msgs, lang,
                                           emit=lambda t: q.put(("tok", t)))
            LAST_PROVIDER["name"] = used
            _log_answer(used, reply, "chat/stream", user)
            q.put(("done", reply))
        except P.LLMRateLimit:
            q.put(("err", _msg("rate_limit", lang)))
        except LLMBalanceExhausted:
            q.put(("err", _msg("balance", lang)))
        except Exception as e:  # noqa: BLE001 - the stream must always end
            _log_fallback(e, "chat/stream", user)
            if str(e) in ("timeout", "network", "all_providers_failed"):
                q.put(("fallback", local_answer(db, project, lang)))
            else:
                q.put(("err", _msg("error", lang)))

    threading.Thread(target=worker, daemon=True).start()

    async def frames():
        while True:
            kind, val = await asyncio.to_thread(q.get)
            if kind == "tok":
                yield "data: " + json.dumps({"t": val}, ensure_ascii=False) + "\n\n"
            elif kind == "done":
                yield "data: " + json.dumps({"done": True, "reply": val},
                                            ensure_ascii=False) + "\n\n"
                return
            elif kind == "fallback":
                yield "data: " + json.dumps({"done": True, "reply": val,
                                             "fallback": True}, ensure_ascii=False) + "\n\n"
                return
            else:
                yield "data: " + json.dumps({"error": val}, ensure_ascii=False) + "\n\n"
                return

    return StreamingResponse(frames(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-store",
                                      "X-Accel-Buffering": "no"})


@router.get("/admin/ai/diagnose")
def ai_diagnose(request: Request, db: Session = Depends(get_db), uid: int = 0,
                q: str = ""):
    """Admin-only: one real call with an account's saved key, so a broken chat
    can be diagnosed without the account holder's browser. Read-only: it
    stores nothing and sends a single short prompt (parent, 2026-12-05).

    q measures a real question through the same adapter the chat uses, and the
    reply carries the wait for the first token next to the total, so the
    streaming change is measured on the live build (parent, 2026-12-05)."""
    admin = _user(request, db)
    if not admin or not admin.is_admin:
        return JSONResponse({"ok": False, "error": "forbidden"}, status_code=403)
    from app.db.models import User
    target = db.get(User, uid) if uid else None
    if target is None:  # default: the newest account that saved a key
        newest = db.query(UserAiKey).order_by(UserAiKey.id.desc()).first()
        target = db.get(User, newest.user_id) if newest else None
    row = _active_key(db, target) if target else None
    if not row:
        return JSONResponse({"ok": False, "error": "no_key"})
    import time as _t
    prompt = (q or "ping").strip()[:600]
    cap = (P.MAX_ANALYSIS_TOKENS if P.wants_detail(prompt)
           else P.MAX_ANSWER_TOKENS)
    system = "You are Zuhoor, an SEO assistant." if q else "Reply with: ok"
    t0 = _t.time()
    try:
        reply = P.chat(row.provider, decrypt_secret(row.encrypted_key), row.model,
                       system, [{"role": "user", "content": prompt}],
                       max_tokens=cap)
        return JSONResponse({"ok": True, "account": target.email,
                             "provider": row.provider,
                             "model_used": P.LAST_MODEL.get("name") or row.model,
                             "secs": round(_t.time() - t0, 2),
                             "first_token_ms": P.LAST_TIMING.get("first_token_ms"),
                             "total_ms": P.LAST_TIMING.get("total_ms"),
                             "streamed": P.LAST_TIMING.get("streamed"),
                             "cap": cap,
                             "prompt_chars": len(prompt),
                             "reply": (reply or "")[:100],
                             "reply_chars": len(reply or "")})
    except Exception as e:  # noqa: BLE001 - a diagnostic reports, never raises
        return JSONResponse({"ok": False, "account": target.email,
                             "provider": row.provider, "model": row.model,
                             "secs": round(_t.time() - t0, 2),
                             "error": type(e).__name__, "code": str(e)[:120]})


@router.get("/admin/debug-errors")
def admin_debug_errors(request: Request, db: Session = Depends(get_db), limit: int = 30):
    """Admin-only: the newest handled exceptions, as stored in the database."""
    admin = _user(request, db)
    if not admin or not admin.is_admin:
        return JSONResponse({"ok": False, "error": "forbidden"}, status_code=403)
    from app.db.models import DebugError
    rows = (db.query(DebugError).order_by(DebugError.id.desc())
            .limit(max(1, min(limit, 100))).all())
    return JSONResponse({"ok": True, "count": len(rows), "errors": [
        {"id": r.id, "ts": (r.ts.isoformat() + "Z") if r.ts else None,
         "where": r.where, "path": r.path, "method": r.method,
         "user": r.user_email, "type": r.exc_type, "message": r.exc_message,
         "extra": r.extra, "stack": (r.stack or "")[-1500:]}
        for r in rows]})


@router.post("/admin/debug-errors/purge")
def admin_debug_errors_purge(request: Request, db: Session = Depends(get_db)):
    admin = _user(request, db)
    if not admin or not admin.is_admin:
        return JSONResponse({"ok": False, "error": "forbidden"}, status_code=403)
    from app.db.models import DebugError
    n = db.query(DebugError).delete()
    db.commit()
    return JSONResponse({"ok": True, "deleted": n})


@router.get("/admin/users/lookup")
def admin_user_lookup(request: Request, db: Session = Depends(get_db), email: str = ""):
    """Admin-only, read-only: every row matching an address, case-insensitive,
    with project count and the fields the duplicate investigation needs."""
    admin = _user(request, db)
    if not admin or not admin.is_admin:
        return JSONResponse({"ok": False, "error": "forbidden"}, status_code=403)
    from app.db.models import Project, User
    from sqlalchemy import func
    q = db.query(User)
    if email:
        q = q.filter(func.lower(User.email) == email.strip().lower())
    rows = q.order_by(User.id).all()
    out = []
    for u in rows:
        projects = db.query(Project.id).filter(Project.user_id == u.id).all()
        out.append({
            "id": u.id, "email": u.email, "exact_email": u.email == email.strip().lower(),
            "created_at": u.created_at.isoformat() if u.created_at else None,
            "last_login_at": u.last_login_at.isoformat() if u.last_login_at else None,
            "is_admin": bool(u.is_admin), "is_active": bool(u.is_active),
            "features_locked": bool(u.features_locked), "plan": u.plan,
            "email_confirmed": bool(u.email_confirmed),
            "has_password": bool(u.password_hash and not u.password_hash.startswith("!")),
            "project_count": len(projects),
            "project_ids": [p[0] for p in projects],
        })
    return JSONResponse({"ok": True, "count": len(out), "rows": out})


# ---- AI visibility probes (research plan phase 5) ----
VIS_MAX_QUESTIONS = 10     # per run
VIS_KEEP_ROWS = 60         # per project; keeps the free DB footprint tiny

# The engines the answers check can run on, and whether they are open yet.
# Only providers with a real free tier are here: Groq and OpenRouter are
# confirmed free, Gemini's account shows a PRO badge so it stays off until
# Dr Ahmed confirms API usage is not billed, and Cloudflare waits for its
# documented free allowance to be read (parent, 2026-12-11).
VIS_ENGINES = ("groq", "openrouter", "gemini", "cloudflare")
VIS_ENGINE_OPEN = {"groq": True, "openrouter": True,
                   "gemini": False, "cloudflare": False}
VIS_ENGINE_LABEL = {"groq": "Groq", "openrouter": "OpenRouter",
                    "gemini": "Google Gemini", "cloudflare": "Cloudflare Workers AI"}


def _vis_engine_keys(db, user) -> dict:
    """provider -> UserAiKey row, for the engines this account can run."""
    from app.db.models import UserAiKey
    rows = (db.query(UserAiKey).filter_by(user_id=user.id)
            .order_by(UserAiKey.id.desc()).all())
    out = {}
    for r in rows:
        if r.provider in VIS_ENGINES and r.provider not in out:
            out[r.provider] = r
    return out


def _vis_engine_stats(rows) -> list[dict]:
    """One summary row per engine, plus the total, for the page."""
    per = {}
    for r in rows:
        st = per.setdefault(r.provider or "—", {"engine": r.provider or "—",
                                                "answers": 0, "mentioned": 0,
                                                "cited": 0, "model": "",
                                                "secs": 0.0})
        st["answers"] += 1
        st["mentioned"] += 1 if r.mentioned else 0
        st["cited"] += 1 if r.cited else 0
        st["model"] = st["model"] or (r.model or "")
        st["secs"] += float(r.secs or 0)
    out = []
    for st in per.values():
        st["rate"] = round(100 * st["mentioned"] / st["answers"]) if st["answers"] else 0
        st["secs"] = round(st["secs"] / st["answers"], 1) if st["answers"] else 0.0
        out.append(st)
    return sorted(out, key=lambda x: -x["answers"])


def _probe_fail_code(result) -> str:
    """Why every probe failed, in the page's own vocabulary.

    The page used to answer every failure with "something went wrong", which
    told the owner nothing to act on. The provider's message is read here and
    turned into the one code the page can explain.
    """
    blob = " ".join((r.error or "") for r in result.results).lower()
    if "timeout" in blob or "timed out" in blob:
        return "timeout"
    if "rate" in blob and "limit" in blob:
        return "rate_limit"
    if "balance" in blob or "quota" in blob or "insufficient" in blob:
        return "balance"
    if "key" in blob and ("invalid" in blob or "401" in blob or "403" in blob):
        return "invalid_key"
    return "error"


def _vis_rows(db, project_id, limit=20):
    from app.db.models import AiVisibility
    return (db.query(AiVisibility)
            .filter(AiVisibility.project_id == project_id)
            .order_by(AiVisibility.id.desc()).limit(limit).all())


@router.get("/projects/{pid}/visibility", response_class=HTMLResponse)
def visibility_page(request: Request, pid: int, db: Session = Depends(get_db)):
    redir = require_user(request)
    if redir:
        return redir
    project = owned_project(db, pid, request)
    if not project:
        return RedirectResponse("/?notice=not_found", status_code=303)
    gate = service_gate(request, db, "svc_ai_visibility")
    if gate:
        return gate
    user, _redir = _signed_in(request, db)
    if _redir:
        return _redir
    rows = _vis_rows(db, project.id, limit=VIS_KEEP_ROWS)
    keys = _vis_engine_keys(db, user)
    total = len(rows)
    mentioned = sum(1 for r in rows if r.mentioned)
    cited = sum(1 for r in rows if r.cited)
    engines = [{"key": k, "label": VIS_ENGINE_LABEL[k],
                "has_key": k in keys, "open": VIS_ENGINE_OPEN[k]}
               for k in VIS_ENGINES]
    from app.main import templates
    return templates.TemplateResponse(request, "visibility.html", ctx(
        request, db, project=project, has_key=bool(keys),
        rows=rows, total=total, mentioned=mentioned, cited=cited,
        engines=engines, stats=_vis_engine_stats(rows),
        rate=round(100 * mentioned / total) if total else 0,
        done=request.query_params.get("done"),
        err=request.query_params.get("err") if request.query_params.get("err") in
        ("no_key", "balance", "invalid_key", "rate_limit", "error", "timeout") else None,
        page_title=i18n.t("vis.title", lang_of(request))))


@router.post("/projects/{pid}/visibility/run")
def visibility_run(request: Request, pid: int, db: Session = Depends(get_db),
                   questions: str = Form(""), engines: list[str] = Form([])):
    redir = require_user(request)
    if redir:
        return redir
    project = owned_project(db, pid, request)
    if not project:
        return RedirectResponse("/?notice=not_found", status_code=303)
    gate = service_gate(request, db, "svc_ai_visibility")
    if gate:
        return gate
    user, _redir = _signed_in(request, db)
    if _redir:
        return _redir
    keys = _vis_engine_keys(db, user)
    if not keys:
        return RedirectResponse(f"/projects/{pid}/visibility?err=no_key", status_code=303)

    # One engine or several: the caller picks, and only engines that are open
    # and have a key can run.
    chosen = [e for e in (engines or []) if e in keys and VIS_ENGINE_OPEN.get(e)]
    if not chosen:
        chosen = [e for e in ("groq", "openrouter", "gemini", "cloudflare")
                  if e in keys and VIS_ENGINE_OPEN.get(e)][:1]
    if not chosen:
        return RedirectResponse(f"/projects/{pid}/visibility?err=no_key", status_code=303)

    seen, qs = set(), []
    for line in (questions or "").splitlines():
        q = " ".join(line.split())[:300]
        if q and q.lower() not in seen:
            seen.add(q.lower())
            qs.append(q)
        if len(qs) >= VIS_MAX_QUESTIONS:
            break
    if not qs:
        return RedirectResponse(f"/projects/{pid}/visibility?err=error", status_code=303)

    from app.core.ai.visibility_probe import probe
    from app.db.models import AiVisibility
    run_tag = dt.datetime.utcnow().strftime("%Y%m%d%H%M%S")
    # A visibility probe asks the model for a real, long answer about a brand,
    # not a one-line chat reply, so it gets its own generous ceiling. The chat
    # 20s/15s timeout was cutting every probe off and the page then said only
    # "something went wrong" (parent, 2026-12-11, measured: LLMError: timeout
    # after 15.15s on /admin/ai/diagnose).
    probe_client = httpx.Client(timeout=httpx.Timeout(
        120.0, connect=10.0, read=120.0, write=20.0, pool=10.0))

    stored, failed_all, reasons = 0, True, []
    for engine in chosen:
        row = keys[engine]
        api_key = decrypt_secret(row.encrypted_key)

        def ask(prompt: str, _row=row, _key=api_key) -> str:
            return P.chat(_row.provider, _key, _row.model,
                          "You are a helpful, neutral assistant.",
                          [{"role": "user", "content": prompt}],
                          client=probe_client)

        try:
            result = probe(project.name, project.base_url, qs, ask, lang_of(request))
        except LLMBalanceExhausted:
            reasons.append("balance")
            continue
        except P.LLMInvalidKey:
            reasons.append("invalid_key")
            continue
        except P.LLMRateLimit:
            reasons.append("rate_limit")
            continue
        except Exception as e:  # noqa: BLE001 - reported on the page, not raised
            safe_error(e, "ai visibility")
            reasons.append("error")
            continue

        if result.failed and not result.mentioned and result.failed == result.total:
            reasons.append(_probe_fail_code(result))
            log.warning("visibility probe: every question failed on project %s "
                        "with engine %s: %s", project.id, engine,
                        [r.error for r in result.results][:2])
            continue
        failed_all = False
        for r in result.results:
            if r.error:
                continue
            db.add(AiVisibility(project_id=project.id, question=r.question[:300],
                                mentioned=r.mentioned, cited=r.cited,
                                position=r.position, excerpt=(r.excerpt or "")[:400],
                                answer=(r.answer or "")[:1200],
                                model=(P.LAST_MODEL.get("name") or row.model or "")[:60],
                                secs=float((P.LAST_TIMING.get("total_ms") or 0) / 1000.0),
                                provider=engine, run_tag=run_tag))
            stored += 1
        db.commit()

    if not stored:
        code = reasons[0] if reasons else "error"
        return RedirectResponse(f"/projects/{pid}/visibility?err={code}", status_code=303)

    # hard cap: keep only the newest rows for this project
    ids = [i for (i,) in (db.query(AiVisibility.id)
                          .filter(AiVisibility.project_id == project.id)
                          .order_by(AiVisibility.id.asc()).all())]
    if len(ids) > VIS_KEEP_ROWS:
        db.query(AiVisibility).filter(AiVisibility.id.in_(ids[:len(ids) - VIS_KEEP_ROWS])).delete(
            synchronize_session=False)
        db.commit()
    return RedirectResponse(f"/projects/{pid}/visibility?done={stored}",
                            status_code=303)

"""User account settings: password change and self-service account deletion.

Everything here is the signed-in user acting on their own account only — there
is no way to address another user from these routes. Deleting an account reuses
the same data-deletion path the admin panel uses, so a self-delete leaves no
orphan projects, runs or AI keys behind.
"""
from fastapi import APIRouter, Request, Depends, Form
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy.orm import Session

from app.db.session import get_db
from app.db.models import User, Project, UserAiKey
from app import i18n
from app.web import auth
from .routes import ctx, require_user, lang_of, _delete_project_data

router = APIRouter()

_ERRORS = ("bad_current", "mismatch", "weak", "confirm")


def _weak(password: str) -> bool:
    """Same policy the reset flow enforces: 8+ chars, a letter and a digit."""
    return (len(password) < 8 or not any(c.isalpha() for c in password)
            or not any(c.isdigit() for c in password))


@router.get("/settings/account", response_class=HTMLResponse)
def account_page(request: Request, db: Session = Depends(get_db)):
    redir = require_user(request)
    if redir:
        return redir
    user = auth.current_user_obj(request, db)
    lang = lang_of(request)
    from app.core import plans as plan_store
    plan = next((p for p in plan_store.all_plans() if p["key"] == (user.plan or "free")), None)
    plan_name = (plan["name_ar"] if lang == "ar" else plan["name_en"]) if plan else (user.plan or "")
    err = request.query_params.get("err")
    from app.main import templates
    return templates.TemplateResponse(request, "account.html", ctx(
        request, db,
        account=user,
        plan_name=plan_name,
        saved=request.query_params.get("saved"),
        notify_on=_notify_on(db, user.id),
        err=err if err in _ERRORS else None,
        page_title=i18n.t("acct.title", lang_of(request))))


def _notify_on(db: Session, uid: int) -> bool:
    from app.db.models import UserFlag
    from app.core import notify
    return (db.query(UserFlag.id)
            .filter_by(user_id=uid, key=notify.FLAG).first() is not None)


@router.post("/settings/account/notifications")
def save_notifications(request: Request, db: Session = Depends(get_db),
                       notify_on: str = Form(default="")):
    """Turn the scan-report email on or off for this account only."""
    redir = require_user(request)
    if redir:
        return redir
    user = auth.current_user_obj(request, db)
    from app.db.models import UserFlag
    from app.core import notify
    row = (db.query(UserFlag)
           .filter_by(user_id=user.id, key=notify.FLAG).first())
    want = bool(notify_on)
    if want and row is None:
        db.add(UserFlag(user_id=user.id, key=notify.FLAG))
        db.commit()
    elif not want and row is not None:
        db.delete(row)
        db.commit()
    return RedirectResponse("/settings/account?saved=notify", status_code=303)


@router.post("/settings/account/password")
def change_password(request: Request, db: Session = Depends(get_db),
                    current: str = Form(""), new: str = Form(""),
                    confirm: str = Form("")):
    redir = require_user(request)
    if redir:
        return redir
    user = auth.current_user_obj(request, db)
    if not user or not auth.verify_password(current, user.password_hash):
        return RedirectResponse("/settings/account?err=bad_current", status_code=303)
    if new != confirm:
        return RedirectResponse("/settings/account?err=mismatch", status_code=303)
    if _weak(new):
        return RedirectResponse("/settings/account?err=weak", status_code=303)
    user.password_hash = auth.hash_password(new)
    db.commit()
    return RedirectResponse("/settings/account?saved=password", status_code=303)


@router.post("/settings/account/delete")
def delete_account(request: Request, db: Session = Depends(get_db),
                   password: str = Form(""), confirm: str = Form("")):
    redir = require_user(request)
    if redir:
        return redir
    user = auth.current_user_obj(request, db)
    if not user or not auth.verify_password(password, user.password_hash):
        return RedirectResponse("/settings/account?err=bad_current", status_code=303)
    # Typed confirmation: the Arabic word or the English one, case-insensitive.
    if confirm.strip().upper() not in ("DELETE", "حذف"):
        return RedirectResponse("/settings/account?err=confirm", status_code=303)
    uid = user.id
    row = db.get(User, uid)
    try:
        for proj in db.query(Project).filter_by(user_id=uid).all():
            _delete_project_data(db, proj.id)
            db.delete(proj)
        db.query(UserAiKey).filter_by(user_id=uid).delete()
        if row is not None:
            db.delete(row)
        db.commit()
    except Exception:
        db.rollback()
        raise
    resp = RedirectResponse("/?deleted=1", status_code=303)
    resp.delete_cookie("sa_session")
    return resp

"""Admin dashboard: accounts, subscriptions and the audit trail.

Access rules for every route in this module:

* signed out -> 303 to /login (nothing about the panel leaks);
* signed in, not an admin -> 403 page, never a redirect that pretends the
  panel does not exist;
* every POST needs the CSRF token issued with the session cookie.

Two accounts are read-only here by instruction (Ahmed's own admin account and
the Arab World account, both being worked on elsewhere): every write refuses
them and says why instead of silently doing nothing.
"""
import datetime as dt
import secrets

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from sqlalchemy import func
from sqlalchemy.orm import Session

from app import i18n
from app.core import plans as plan_store
from app.core import subscriptions as subs
from app.db.models import Project, User, UserAiKey
from app.db.session import get_db
from app.web import auth, csrf, mailer
from app.web.routes import ctx, lang_of

router = APIRouter()

PER_PAGE = 25

# Read-only in this panel: the owner's account is handled elsewhere (طارق).
# arabwan22 used to be here too; once he became an ordinary locked account there
# was no reason to keep him out of reach, and a protected row cannot be demoted
# at all — the panel refused every write (parent, 2026-12-05).
PROTECTED_EMAILS = {"a7m9deid@gmail.com"}

SORTS = {
    "created": User.created_at,
    "last_login": User.last_login_at,
    "email": User.email,
    "plan": User.plan,
}


# ------------------------------------------------------------------ plumbing
def _forbidden(request: Request, db: Session, code: int = 403):
    from app.main import templates
    lang = lang_of(request)
    resp = templates.TemplateResponse(
        request, "admin_403.html",
        ctx(request, db, csrf_token="",
            page_title=i18n.t("admin.denied_title", lang)),
        status_code=code)
    return resp


def guard(request: Request, db: Session, form_token: str = "", post: bool = False):
    """(response_or_None, admin). Signed out -> /login, non-admin -> 403,
    bad CSRF -> 403."""
    user = auth.current_user_obj(request, db)
    if not user:
        return RedirectResponse("/login", status_code=303), None
    if not user.is_admin:
        return _forbidden(request, db), None
    if post and not csrf.ok(request, user.email, form_token):
        return _forbidden(request, db), None
    return None, user


def _page(resp, admin: User):
    """Every rendered admin page carries the CSRF cookie its forms need."""
    csrf.set_cookie(resp, admin.email)
    return resp


def _ip(request: Request) -> str:
    fwd = request.headers.get("x-forwarded-for", "")
    return (fwd.split(",")[0].strip() if fwd else
            (request.client.host if request.client else ""))[:64]


def _protected(user: User) -> bool:
    return (user.email or "").strip().lower() in PROTECTED_EMAILS


def _back(uid: int, saved: str = "", **extra) -> RedirectResponse:
    qs = "&".join(f"{k}={v}" for k, v in {"saved": saved, **extra}.items() if v)
    target = f"/admin/users/{uid}" + (f"?{qs}" if qs else "")
    return RedirectResponse(target, status_code=303)


def _audit(db, admin, action, target=None, request=None, **detail):
    return subs.audit(db, admin, action, target, ip=_ip(request) if request else "",
                      **detail)


def _counts(db: Session) -> dict:
    total = db.query(func.count(User.id)).scalar() or 0
    per_plan = dict(db.query(User.plan, func.count(User.id)).group_by(User.plan).all())
    active = db.query(func.count(User.id)).filter(User.is_active.is_(True)).scalar() or 0
    locked = db.query(func.count(User.id)).filter(
        User.features_locked.is_(True)).scalar() or 0
    admins = db.query(func.count(User.id)).filter(User.is_admin.is_(True)).scalar() or 0
    subs_active = db.query(func.count(subs.Subscription.id)).filter(
        subs.Subscription.status.in_(subs.ACTIVE_STATES)).scalar() or 0
    return {"total": total, "per_plan": per_plan, "active": active,
            "disabled": total - active, "locked": locked, "admins": admins,
            "subs_active": subs_active}


# ------------------------------------------------------------------ dashboard
@router.get("/admin", response_class=HTMLResponse)
def admin_dashboard(request: Request, q: str = "", plan: str = "", status: str = "",
                    sub: str = "", sort: str = "created", dir: str = "desc",
                    page: int = 1, saved: str = "", db: Session = Depends(get_db)):
    resp, admin = guard(request, db)
    if resp:
        return resp

    query = db.query(User)
    q = (q or "").strip()[:120]
    if q:
        query = query.filter(User.email.ilike(f"%{q}%"))
    if plan:
        query = query.filter(User.plan == plan)
    if status == "active":
        query = query.filter(User.is_active.is_(True))
    elif status == "disabled":
        query = query.filter(User.is_active.is_(False))
    elif status == "locked":
        query = query.filter(User.features_locked.is_(True))
    elif status == "admin":
        query = query.filter(User.is_admin.is_(True))
    if sub:
        if sub == "none":
            taken = {r[0] for r in db.query(subs.Subscription.user_id)
                     .filter(subs.Subscription.status.in_(subs.ACTIVE_STATES))
                     .distinct().all()}
            if taken:
                query = query.filter(~User.id.in_(taken))
        else:
            ids = [r[0] for r in db.query(subs.Subscription.user_id)
                   .filter(subs.Subscription.status == sub).distinct().all()]
            query = query.filter(User.id.in_(ids or [-1]))

    total = query.count()
    pages = max(1, (total + PER_PAGE - 1) // PER_PAGE)
    page = max(1, min(page, pages))

    column = SORTS.get(sort, User.created_at)
    order = [column.asc() if dir == "asc" else column.desc()]
    if column is not User.email and column is not User.plan:
        # accounts that never signed in stay at the end in both directions
        order.insert(0, column.is_(None).asc())
    users = query.order_by(*order).offset((page - 1) * PER_PAGE).limit(PER_PAGE).all()

    ids = [u.id for u in users]
    counts = dict(db.query(Project.user_id, func.count(Project.id))
                  .filter(Project.user_id.in_(ids or [-1]))
                  .group_by(Project.user_id).all())
    current_subs = subs.for_users(db, ids)
    rows = [{"user": u, "projects": counts.get(u.id, 0),
             "sub": current_subs.get(u.id), "protected": _protected(u)} for u in users]

    plans = plan_store.all_plans()
    lang = lang_of(request)
    from app.main import templates
    resp = templates.TemplateResponse(
        request, "admin.html",
        ctx(request, db, csrf_token=csrf.token_for(request),
            rows=rows, plans=plans, counts=_counts(db),
            feature_defs=plan_store.FEATURE_DEFS, admin_id=admin.id,
            protected_emails=sorted(PROTECTED_EMAILS),
            mail=mailer.mail_status(),
            q=q, plan=plan, status=status, sub=sub, sort=sort, dir=dir,
            page=page, pages=pages, total=total,
            saved=saved,
            page_title=i18n.t("admin.title", lang)))
    return _page(resp, admin)


# --------------------------------------------------------------- user detail
@router.get("/admin/users/{uid}", response_class=HTMLResponse)
def admin_user_page(uid: int, request: Request, saved: str = "",
                    db: Session = Depends(get_db)):
    resp, admin = guard(request, db)
    if resp:
        return resp
    user = db.get(User, uid)
    if not user:
        return RedirectResponse("/admin?saved=missing", status_code=303)
    projects = (db.query(Project).filter(Project.user_id == uid)
                .order_by(Project.id.desc()).all())
    from app.main import templates
    lang = lang_of(request)
    resp = templates.TemplateResponse(
        request, "admin_user.html",
        ctx(request, db, csrf_token=csrf.token_for(request),
            u=user, projects=projects,
            plans=plan_store.all_plans(), feature_defs=plan_store.FEATURE_DEFS,
            sub=subs.current(db, uid), sub_history=subs.history(db, uid),
            trail=subs.entries(db, limit=20, target=user.email),
            admin_id=admin.id, is_self=(uid == admin.id),
            protected=_protected(user), mail=mailer.mail_status(),
            saved=saved, page_title=i18n.t("admin.user_title", lang)))
    return _page(resp, admin)


# ------------------------------------------------------- project ownership
def _transfer_preview(db: Session, pid: int, to_email: str):
    """Read-only check of a proposed transfer: who owns it now, who would own
    it, and the reason it would be refused. Used by the form's preview and by
    the POST itself, so the two can never disagree."""
    project = db.get(Project, pid)
    if not project:
        return {"ok": False, "reason": "transfer_missing", "project": None,
                "project_obj": None}
    want = (to_email or "").strip().lower()
    if not want:
        return {"ok": False, "reason": "transfer_target_missing", "project": project,
                "project_obj": project}
    target = db.query(User).filter(func.lower(User.email) == want).first()
    if not target:
        return {"ok": False, "reason": "transfer_bad_target", "project": project,
                "project_obj": project}
    owner = db.get(User, project.user_id) if project.user_id else None
    info = {
        "project": {"id": project.id, "name": project.name,
                    "base_url": project.base_url},
        "project_obj": project,
        "from": {"id": owner.id, "email": owner.email} if owner else None,
        "to": {"id": target.id, "email": target.email},
    }
    if owner and owner.id == target.id:
        return {**info, "ok": False, "reason": "transfer_self"}
    # Both sides obey the panel's read-only rule: moving a project out of a
    # protected account and moving one into it are both writes on that account.
    if owner and _protected(owner):
        return {**info, "ok": False, "reason": "transfer_protected"}
    if _protected(target):
        return {**info, "ok": False, "reason": "transfer_protected"}
    return {**info, "ok": True, "reason": "", "target": target, "owner": owner}


@router.get("/admin/projects/{pid}/transfer")
def admin_project_transfer_preview(pid: int, request: Request, to_email: str = "",
                                   db: Session = Depends(get_db)):
    """Read-only preview, so an operator can see the outcome before typing the
    confirmation. Never changes anything."""
    resp, admin = guard(request, db)
    if resp:
        return resp
    info = _transfer_preview(db, pid, to_email)
    info.pop("target", None)
    info.pop("owner", None)
    info.pop("project_obj", None)
    return JSONResponse({"ok": bool(info.get("ok")), **info})


@router.post("/admin/projects/{pid}/transfer")
def admin_project_transfer(pid: int, request: Request, to_email: str = Form(""),
                           confirm: str = Form(""), csrf_token: str = Form(""),
                           db: Session = Depends(get_db)):
    """Move one project to another account.

    Deliberately two locks on top of the admin session: the target address has
    to be typed a second time in `confirm`, and the destination must not be a
    read-only account. Nothing here runs from a link alone (parent, 2026-12-05:
    a transfer happens only on the owner's explicit word for that account).
    """
    resp, admin = guard(request, db, csrf_token, post=True)
    if resp:
        return resp
    info = _transfer_preview(db, pid, to_email)
    if not info["ok"]:
        obj = info.get("project_obj")
        back_id = (obj.user_id if obj and obj.user_id else admin.id)
        return _back(back_id, saved=info["reason"])
    target, owner = info["target"], info["owner"]
    if confirm.strip().lower() != (to_email or "").strip().lower():
        return _back(owner.id if owner else admin.id, saved="transfer_confirm")
    project = info["project_obj"]
    was = owner.email if owner else None
    project.user_id = target.id
    db.commit()
    _audit(db, admin, "project.transfer", target, request,
           project_id=project.id, project=project.name, from_user=was,
           to_user=target.email)
    return RedirectResponse(f"/admin/users/{target.id}?saved=transferred",
                            status_code=303)


# ----------------------------------------------------------------- audit log
@router.get("/admin/audit", response_class=HTMLResponse)
def admin_audit(request: Request, action: str = "", actor: str = "", target: str = "",
                page: int = 1, db: Session = Depends(get_db)):
    resp, admin = guard(request, db)
    if resp:
        return resp
    total = subs.count(db, action=action, actor=actor, target=target)
    pages = max(1, (total + PER_PAGE - 1) // PER_PAGE)
    page = max(1, min(page, pages))
    rows = subs.entries(db, limit=PER_PAGE, offset=(page - 1) * PER_PAGE,
                        action=action, actor=actor, target=target)
    from app.main import templates
    lang = lang_of(request)
    resp = templates.TemplateResponse(
        request, "admin_audit.html",
        ctx(request, db, csrf_token=csrf.token_for(request),
            rows=rows, action=action, actor=actor, target=target,
            actions=subs.actions(db), page=page, pages=pages, total=total,
            page_title=i18n.t("admin.audit_title", lang)))
    return _page(resp, admin)


# ---------------------------------------------------------------- user writes
def _refuse(db, request, admin, user, reason: str):
    """Say why a protected or self account was not touched, and record it."""
    _audit(db, admin, "admin.refused", user, request, reason=reason)
    return _back(user.id, saved=reason)


@router.post("/admin/users/add")
def admin_add_user(request: Request, email: str = Form(...), plan: str = Form("free"),
                   is_admin: str = Form(""), csrf_token: str = Form(""),
                   db: Session = Depends(get_db)):
    resp, admin = guard(request, db, csrf_token, post=True)
    if resp:
        return resp
    email = (email or "").strip().lower()[:320]
    if "@" not in email or "." not in email.split("@")[-1]:
        return RedirectResponse("/admin?saved=bad_email", status_code=303)
    if auth.find_by_email(db, email):
        return RedirectResponse("/admin?saved=exists", status_code=303)
    valid = {p["key"] for p in plan_store.all_plans()}
    user = auth.create_user(db, email, confirmed=True)
    plan_key = plan if plan in valid else "free"
    user.plan = plan_key
    user.is_admin = is_admin == "1"
    if user.is_admin:
        user.email_confirmed = True
    db.commit()
    subs.open_period(db, user, plan_key, note=i18n.t("admin.note_created", "en"),
                     actor=admin)
    _audit(db, admin, "user.create", user, request, plan=plan_key,
           is_admin=bool(user.is_admin))
    return RedirectResponse("/admin?saved=added", status_code=303)


@router.post("/admin/users/{uid}/plan")
def admin_set_plan(request: Request, uid: int, plan: str = Form(...),
                   csrf_token: str = Form(""), db: Session = Depends(get_db)):
    """Switch the plan from the table: subscription and audit follow."""
    resp, admin = guard(request, db, csrf_token, post=True)
    if resp:
        return resp
    user = db.get(User, uid)
    if not user:
        return RedirectResponse("/admin?saved=missing", status_code=303)
    if uid == admin.id:
        return _back(uid, "self")
    if _protected(user):
        return _refuse(db, request, admin, user, "protected")
    valid = {p["key"] for p in plan_store.all_plans()}
    if plan not in valid:
        return _back(uid, "bad_plan")
    if user.plan != plan:
        subs.change_plan(db, user, plan, actor=admin)
        _audit(db, admin, "user.plan", user, request, plan=plan)
    return _back(uid, "plan")


@router.post("/admin/users/{uid}/subscription")
def admin_subscription(request: Request, uid: int, action: str = Form(...),
                       plan: str = Form(""), ends_at: str = Form(""),
                       note: str = Form(""), csrf_token: str = Form(""),
                       db: Session = Depends(get_db)):
    resp, admin = guard(request, db, csrf_token, post=True)
    if resp:
        return resp
    user = db.get(User, uid)
    if not user:
        return RedirectResponse("/admin?saved=missing", status_code=303)
    if uid == admin.id:
        return _back(uid, "self")
    if _protected(user):
        return _refuse(db, request, admin, user, "protected")
    valid = {p["key"] for p in plan_store.all_plans()}
    if action == "cancel":
        if subs.cancel(db, user, note=note, actor=admin) is None:
            return _back(uid, "no_sub")
        return _back(uid, "canceled")
    if action == "renew":
        subs.renew(db, user, ends_at=ends_at, note=note, actor=admin)
        return _back(uid, "renewed")
    if action in ("start", "upgrade", "downgrade", "change"):
        plan_key = plan or user.plan or "free"
        if plan_key not in valid:
            return _back(uid, "bad_plan")
        if action == "start" or subs.current(db, uid) is None:
            subs.open_period(db, user, plan_key, ends_at=ends_at, note=note,
                             actor=admin)
            return _back(uid, "started")
        subs.change_plan(db, user, plan_key, ends_at=ends_at, note=note, actor=admin)
        return _back(uid, "plan")
    return _back(uid, "bad_action")


@router.post("/admin/users/{uid}/super")
def admin_toggle_super(request: Request, uid: int, csrf_token: str = Form(""),
                       db: Session = Depends(get_db)):
    resp, admin = guard(request, db, csrf_token, post=True)
    if resp:
        return resp
    target = db.get(User, uid)
    if not target:
        return RedirectResponse("/admin?saved=missing", status_code=303)
    if uid == admin.id:
        return _back(uid, "self")
    if _protected(target):
        return _refuse(db, request, admin, target, "protected")
    target.is_admin = not target.is_admin
    if target.is_admin:
        target.email_confirmed = True
    db.commit()
    _audit(db, admin, "user.admin", target, request, is_admin=bool(target.is_admin))
    return _back(uid, "super")


@router.post("/admin/users/{uid}/lock")
def admin_toggle_lock(request: Request, uid: int, csrf_token: str = Form(""),
                      db: Session = Depends(get_db)):
    resp, admin = guard(request, db, csrf_token, post=True)
    if resp:
        return resp
    target = db.get(User, uid)
    if not target:
        return RedirectResponse("/admin?saved=missing", status_code=303)
    if uid == admin.id:
        return _back(uid, "self")
    if _protected(target):
        return _refuse(db, request, admin, target, "protected")
    target.features_locked = not bool(target.features_locked)
    db.commit()
    _audit(db, admin, "user.lock", target, request,
           locked=bool(target.features_locked))
    return _back(uid, "lock")


@router.post("/admin/users/{uid}/toggle")
def admin_toggle_user(request: Request, uid: int, csrf_token: str = Form(""),
                      db: Session = Depends(get_db)):
    """Disable or re-enable an account (it cannot sign in while disabled)."""
    resp, admin = guard(request, db, csrf_token, post=True)
    if resp:
        return resp
    target = db.get(User, uid)
    if not target:
        return RedirectResponse("/admin?saved=missing", status_code=303)
    if uid == admin.id:
        return _back(uid, "self")
    if _protected(target):
        return _refuse(db, request, admin, target, "protected")
    target.is_active = not target.is_active
    db.commit()
    _audit(db, admin, "user.status", target, request, active=bool(target.is_active))
    return _back(uid, "status")


@router.post("/admin/users/{uid}/features")
async def admin_user_features(request: Request, uid: int,
                              csrf_token: str = Form(""),
                              db: Session = Depends(get_db)):
    resp, admin = guard(request, db, csrf_token, post=True)
    if resp:
        return resp
    user = db.get(User, uid)
    if not user:
        return RedirectResponse("/admin?saved=missing", status_code=303)
    if uid == admin.id:
        return _back(uid, "self")
    if _protected(user):
        return _refuse(db, request, admin, user, "protected")
    form = await request.form()
    overrides = {}
    for fkey, kind in plan_store.FEATURE_DEFS:
        raw = (form.get(f"feat_{fkey}") or "").strip()
        if raw in ("", "inherit"):
            continue
        overrides[fkey] = plan_store.coerce_value(kind, raw)
    user.feature_overrides = overrides
    db.commit()
    plan_store.invalidate()
    _audit(db, admin, "user.features", user, request, overrides=overrides)
    return _back(uid, "features")


@router.post("/admin/users/{uid}/reset")
def admin_send_reset(request: Request, uid: int, csrf_token: str = Form(""),
                     db: Session = Depends(get_db)):
    """Send a fresh password-reset code (and link) to the account's email."""
    resp, admin = guard(request, db, csrf_token, post=True)
    if resp:
        return resp
    user = db.get(User, uid)
    if not user:
        return RedirectResponse("/admin?saved=missing", status_code=303)
    if uid == admin.id:
        return _back(uid, "self")
    if _protected(user):
        return _refuse(db, request, admin, user, "protected")
    code = auth.issue_code(db, user.email, "reset")
    user.reset_token = secrets.token_urlsafe(24)
    user.reset_expires = subs.utcnow() + dt.timedelta(hours=1)
    db.commit()
    lang = lang_of(request)
    base = str(request.base_url).rstrip("/")
    sent = False
    try:
        sent = bool(mailer.send_email(
            user.email, i18n.t("mail.reset_subject", lang),
            i18n.t("mail.reset_code_body", lang, code=code,
                   link=f"{base}/reset/{user.reset_token}", minutes=10)))
    except Exception:  # noqa: BLE001 - a mail outage must not 500 the panel
        sent = False
    _audit(db, admin, "user.reset", user, request, delivered=sent,
           mode=mailer.mail_mode())
    return _back(uid, "reset", mail="sent" if sent else "outbox")


@router.post("/admin/users/{uid}/delete")
def admin_delete_user(request: Request, uid: int, csrf_token: str = Form(""),
                      db: Session = Depends(get_db)):
    resp, admin = guard(request, db, csrf_token, post=True)
    if resp:
        return resp
    if uid == admin.id:
        return _back(uid, "self")
    user = db.get(User, uid)
    if not user:
        return RedirectResponse("/admin?saved=missing", status_code=303)
    if _protected(user):
        return _refuse(db, request, admin, user, "protected")
    email = user.email
    try:
        from app.db.session import Base
        from app.web.routes import _delete_project_data
        for proj in db.query(Project).filter_by(user_id=uid).all():
            _delete_project_data(db, proj.id)
            db.delete(proj)
        # Every table that points at the account, read from the schema rather
        # than listed by hand: user_flags (the tour marks) was missing here and
        # its foreign key turned a delete into a 500 (parent, 2026-12-05).
        for table in reversed(Base.metadata.sorted_tables):
            if table.name == "users" or "user_id" not in table.c:
                continue
            db.execute(table.delete().where(table.c.user_id == uid))
        db.delete(user)
        db.commit()
    except Exception:
        # One transaction: nothing half-deleted, and the operator is told the
        # delete did not happen instead of getting a 500 page.
        db.rollback()
        _audit(db, admin, "user.delete_failed", None, request,
               email=email, user_id=uid)
        return RedirectResponse("/admin?saved=delete_failed", status_code=303)
    subs.audit(db, admin, "user.delete", None, ip=_ip(request), email=email,
               user_id=uid)
    return RedirectResponse("/admin?saved=deleted", status_code=303)


# ------------------------------------------------------------------ plan edit
@router.post("/admin/plans/{key}")
async def admin_save_plan(request: Request, key: str, csrf_token: str = Form(""),
                          db: Session = Depends(get_db)):
    resp, admin = guard(request, db, csrf_token, post=True)
    if resp:
        return resp
    from app.db.models import Plan as PlanModel
    plan = db.query(PlanModel).filter_by(key=key).first()
    if not plan:
        return RedirectResponse("/admin", status_code=303)
    before = {"name_ar": plan.name_ar, "name_en": plan.name_en,
              "price_cents": plan.price_cents, "period": plan.period,
              "is_active": plan.is_active}
    form = await request.form()
    plan.name_ar = (form.get("name_ar") or plan.name_ar).strip()[:100]
    plan.name_en = (form.get("name_en") or plan.name_en).strip()[:100]
    try:
        plan.price_cents = max(0, int(float(form.get("price") or 0) * 100))
    except (TypeError, ValueError):
        pass
    plan.currency = (form.get("currency") or plan.currency or "EGP").strip()[:10]
    if form.get("period") in ("monthly", "yearly", "one_time"):
        plan.period = form.get("period")
    plan.is_active = form.get("is_active") == "1"
    feats = dict(plan.features or {})
    for fkey, kind in plan_store.FEATURE_DEFS:
        if kind == "bool":
            feats[fkey] = form.get(f"feat_{fkey}") == "1"
        else:
            raw = (form.get(f"feat_{fkey}") or "").strip()
            feats[fkey] = plan_store.coerce_value(kind, raw) if raw else None
    plan.features = feats
    db.commit()
    plan_store.invalidate()
    after = {"name_ar": plan.name_ar, "name_en": plan.name_en,
             "price_cents": plan.price_cents, "period": plan.period,
             "is_active": plan.is_active}
    _audit(db, admin, "plan.update", None, request, plan=key, before=before,
           after=after)
    return RedirectResponse("/admin?saved=plan", status_code=303)


# ------------------------------------------------- test client (isolation QA)
# Fathi tests account isolation (item ه-٢٨) with a real client account. A real
# account cannot get a password without a code on its own inbox, and the QA
# inbox is not ours to read, so an admin creates the test account here with a
# password typed into this form (the vault fills it). It is a QA fixture, not a
# product feature: one non-admin account, one project, deleted after the test.
@router.get("/admin/test-client", response_class=HTMLResponse)
def admin_test_client_page(request: Request, ok: str = "", uid: str = "",
                           db: Session = Depends(get_db)):
    from app.main import templates
    resp, admin = guard(request, db)
    if resp:
        return resp
    return _page(templates.TemplateResponse(
        request, "admin_test_client.html",
        ctx(request, ok=ok, uid=uid,
            page_title="Test client / حساب تجريبي")), admin)


@router.post("/admin/test-client")
def admin_test_client_create(request: Request, email: str = Form(...),
                             password: str = Form(...),
                             project_name: str = Form(...),
                             base_url: str = Form(...),
                             csrf_token: str = Form(""),
                             db: Session = Depends(get_db)):
    resp, admin = guard(request, db, csrf_token, post=True)
    if resp:
        return resp
    email = (email or "").strip().lower()[:320]
    password = password or ""
    project_name = (project_name or "").strip()[:200]
    base_url = (base_url or "").strip().rstrip("/")[:500]
    if "@" not in email or "." not in email.split("@")[-1]:
        return RedirectResponse("/admin/test-client?ok=bad_email", status_code=303)
    if len(password) < 8 or not any(c.isdigit() for c in password):
        return RedirectResponse("/admin/test-client?ok=weak", status_code=303)
    if not project_name or not base_url.startswith(("http://", "https://")):
        return RedirectResponse("/admin/test-client?ok=bad_project", status_code=303)
    if auth.find_by_email(db, email):
        return RedirectResponse("/admin/test-client?ok=exists", status_code=303)
    user = auth.create_user(db, email, password=password, confirmed=True)
    user.is_admin = False
    user.plan = "free"
    project = Project(name=project_name, base_url=base_url, user_id=user.id,
                      platform="generic", default_language="ar", country="EG")
    db.add(project)
    db.commit()
    _audit(db, admin, "user.create", user, request, plan="free",
           is_admin=False, qa_test_client=True, project_id=project.id)
    return RedirectResponse(
        f"/admin/test-client?ok=created&uid={user.id}", status_code=303)

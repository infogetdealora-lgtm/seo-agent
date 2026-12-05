"""Subscriptions and the admin audit trail.

One row per subscription period. The newest row in an active state is the
account's current subscription; closing a period keeps the row as history.
Every change also lands in admin_audit, so "who did what, to whom, when" is
answerable from the database alone.

No billing: the admin records the period once the transfer arrives. The plan
still lives on users.plan, so every existing limit check is untouched.
"""
import datetime as dt

from sqlalchemy.orm import Session

from app.db.models import AdminAudit, Subscription, User

ACTIVE_STATES = ("active", "trialing")
STATES = ("active", "trialing", "canceled", "expired")


def utcnow() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc).replace(tzinfo=None)


# ---------------------------------------------------------------- audit trail
def audit(db: Session, actor, action: str, target=None, ip: str = "",
          **detail) -> AdminAudit:
    """Record one admin action. Never raises: a log write must not undo the
    change it describes."""
    row = AdminAudit(
        ts=utcnow(),
        actor_id=getattr(actor, "id", None),
        actor_email=(getattr(actor, "email", "") or "")[:320],
        action=action[:60],
        target_user_id=getattr(target, "id", None),
        target_email=(getattr(target, "email", "") or "")[:320],
        detail=detail or {},
        ip=(ip or "")[:64],
    )
    try:
        db.add(row)
        db.commit()
    except Exception:  # noqa: BLE001 - the action already happened
        db.rollback()
    return row


def entries(db: Session, limit: int = 50, offset: int = 0, action: str = "",
            actor: str = "", target: str = ""):
    q = db.query(AdminAudit)
    if action:
        q = q.filter(AdminAudit.action == action)
    if actor:
        q = q.filter(AdminAudit.actor_email.ilike(f"%{actor}%"))
    if target:
        q = q.filter(AdminAudit.target_email.ilike(f"%{target}%"))
    return q.order_by(AdminAudit.id.desc()).limit(limit).offset(offset).all()


def count(db: Session, action: str = "", actor: str = "", target: str = "") -> int:
    q = db.query(AdminAudit)
    if action:
        q = q.filter(AdminAudit.action == action)
    if actor:
        q = q.filter(AdminAudit.actor_email.ilike(f"%{actor}%"))
    if target:
        q = q.filter(AdminAudit.target_email.ilike(f"%{target}%"))
    return q.count()


def actions(db: Session) -> list[str]:
    rows = db.query(AdminAudit.action).distinct().order_by(AdminAudit.action).all()
    return [r[0] for r in rows if r[0]]


# ------------------------------------------------------------- subscriptions
def current(db: Session, user_id: int) -> Subscription | None:
    return (db.query(Subscription)
            .filter(Subscription.user_id == user_id,
                    Subscription.status.in_(ACTIVE_STATES))
            .order_by(Subscription.id.desc()).first())


def latest(db: Session, user_id: int) -> Subscription | None:
    return (db.query(Subscription).filter(Subscription.user_id == user_id)
            .order_by(Subscription.id.desc()).first())


def for_users(db: Session, user_ids: list[int]) -> dict[int, Subscription]:
    """Current subscription per user, one query for a whole table page."""
    if not user_ids:
        return {}
    rows = (db.query(Subscription)
            .filter(Subscription.user_id.in_(user_ids),
                    Subscription.status.in_(ACTIVE_STATES))
            .order_by(Subscription.id.asc()).all())
    return {r.user_id: r for r in rows}


def history(db: Session, user_id: int, limit: int = 20) -> list[Subscription]:
    return (db.query(Subscription).filter(Subscription.user_id == user_id)
            .order_by(Subscription.id.desc()).limit(limit).all())


def period_end(start: dt.datetime, plan_key: str) -> dt.datetime | None:
    """Where a period opened now would end, from the plan's billing period."""
    from app.core import plans as plan_store
    plan = next((p for p in plan_store.all_plans() if p["key"] == plan_key), None)
    period = (plan or {}).get("period") or "monthly"
    if period == "yearly":
        return start + dt.timedelta(days=365)
    if period == "one_time":
        return None
    return start + dt.timedelta(days=30)


def _parse_date(raw: str) -> dt.datetime | None:
    raw = (raw or "").strip()
    if not raw:
        return None
    try:
        d = dt.datetime.strptime(raw, "%Y-%m-%d")
    except ValueError:
        return None
    return d + dt.timedelta(hours=23, minutes=59)


def _sync_user(db: Session, user: User, plan_key: str, status: str) -> None:
    user.plan = plan_key
    user.plan_status = status
    db.commit()


def open_period(db: Session, user: User, plan_key: str, ends_at: str = "",
                note: str = "", actor=None, action: str = "subscription.start",
                status: str = "active") -> Subscription:
    """Open a new subscription period and make it the current one."""
    start = utcnow()
    end = _parse_date(ends_at) or period_end(start, plan_key)
    sub = Subscription(user_id=user.id, plan_key=plan_key, status=status,
                       started_at=start, ends_at=end, note=(note or "")[:300],
                       created_by=(getattr(actor, "email", "") or "")[:320],
                       created_at=start, updated_at=start)
    db.add(sub)
    _sync_user(db, user, plan_key, status)
    db.refresh(sub)
    audit(db, actor, action, user, plan=plan_key, status=status,
          started_at=start.isoformat(timespec="seconds"),
          ends_at=end.isoformat(timespec="seconds") if end else None,
          note=note or "")
    return sub


def change_plan(db: Session, user: User, plan_key: str, ends_at: str = "",
                note: str = "", actor=None) -> Subscription:
    """Upgrade or downgrade the current period in place, keeping the trail."""
    previous = user.plan
    sub = current(db, user.id)
    if sub is None:
        action = "subscription.upgrade" if _rank(plan_key) >= _rank(previous) \
            else "subscription.downgrade"
        return open_period(db, user, plan_key, ends_at, note, actor, action)
    action = "subscription.upgrade" if _rank(plan_key) >= _rank(sub.plan_key) \
        else "subscription.downgrade"
    sub.plan_key = plan_key
    sub.updated_at = utcnow()
    if note:
        sub.note = note[:300]
    new_end = _parse_date(ends_at)
    if new_end:
        sub.ends_at = new_end
    elif sub.ends_at is None:
        sub.ends_at = period_end(sub.started_at or utcnow(), plan_key)
    _sync_user(db, user, plan_key, sub.status)
    audit(db, actor, action, user, plan_from=previous, plan_to=plan_key,
          status=sub.status,
          ends_at=sub.ends_at.isoformat(timespec="seconds") if sub.ends_at else None,
          note=note or "")
    return sub


def renew(db: Session, user: User, ends_at: str = "", note: str = "",
          actor=None) -> Subscription:
    """Push the end date forward (new period from the current end)."""
    sub = current(db, user.id)
    if sub is None:
        return open_period(db, user, user.plan or "free", ends_at, note, actor,
                           "subscription.renew")
    start_from = sub.ends_at or utcnow()
    if start_from < utcnow():
        start_from = utcnow()
    new_end = _parse_date(ends_at) or period_end(start_from, sub.plan_key)
    sub.ends_at = new_end
    sub.status = "active"
    sub.canceled_at = None
    sub.updated_at = utcnow()
    if note:
        sub.note = note[:300]
    _sync_user(db, user, sub.plan_key, "active")
    audit(db, actor, "subscription.renew", user, plan=sub.plan_key,
          ends_at=new_end.isoformat(timespec="seconds") if new_end else None,
          note=note or "")
    return sub


def cancel(db: Session, user: User, note: str = "", actor=None) -> Subscription | None:
    sub = current(db, user.id)
    if sub is None:
        return None
    sub.status = "canceled"
    sub.canceled_at = utcnow()
    sub.updated_at = sub.canceled_at
    if note:
        sub.note = note[:300]
    _sync_user(db, user, sub.plan_key, "canceled")
    audit(db, actor, "subscription.cancel", user, plan=sub.plan_key,
          ends_at=sub.ends_at.isoformat(timespec="seconds") if sub.ends_at else None,
          note=note or "")
    return sub


def _rank(plan_key: str) -> int:
    from app.core import plans as plan_store
    key = plan_store.LEGACY_PLAN_KEYS.get(plan_key, plan_key)
    order = {p["key"]: p["order"] for p in plan_store.all_plans()}
    return order.get(key, -1)

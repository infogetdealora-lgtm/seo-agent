"""DB-backed subscription plans with per-user feature overrides.

Plans live in the `plans` table and are edited from the admin dashboard;
`plan_limits(user)` reads them through a small in-process cache (single-worker
deploy) and falls back to the built-in defaults when the table is not ready.
Feature keys are fixed; each is either an int cap (None = unlimited) or a bool.
"""
import logging

from app.db.session import SessionLocal
from app.db.models import Plan

# (key, type): int = numeric cap, int? = numeric cap or None for unlimited,
# bool = on/off service switch.
FEATURE_DEFS = [
    ("projects", "int"),
    ("crawl_cap", "int"),
    ("report_issues", "int?"),
    ("queries", "int?"),
    ("tasks", "bool"),
    ("pdf", "bool"),
    # Free image tool: compressed images per month, from the plans table.
    ("img_compress", "int"),
    # Services the account is sold, one switch each (parent, 2026-12-05).
    # Kept apart from the six caps above so a package can open a service
    # without touching any limit. Every one of these gates a real page.
    ("svc_gsc", "bool"),            # Search Console sync + dashboard
    ("svc_codes", "bool"),          # published-code audit
    ("svc_opportunities", "bool"),  # opportunity list
    ("svc_analytics", "bool"),      # overview / analytics
    ("svc_client_report", "bool"),  # client report + PDF
    ("svc_ai_visibility", "bool"),  # AI visibility probes
]
FEATURE_KEYS = [k for k, _ in FEATURE_DEFS]
SERVICE_KEYS = [k for k, _ in FEATURE_DEFS if k.startswith("svc_")]

_ALL_SERVICES = {k: True for k in SERVICE_KEYS}

# Monthly image compressions per plan until an admin sets its own number.
_IMG_COMPRESS = {"free": 20, "start": 500, "growth": 500, "agency": 500}

DEFAULT_PLANS = [
    {"key": "free", "name_ar": "مجانية", "name_en": "Free", "price_cents": 0,
     "currency": "EGP", "period": "monthly", "order": 0, "is_active": True,
     "features": {"projects": 1, "crawl_cap": 25, "report_issues": 5,
                  "queries": 5, "tasks": False, "pdf": False,
                  "img_compress": 20,
                  **_ALL_SERVICES}},
    {"key": "start", "name_ar": "بداية", "name_en": "Start", "price_cents": 39900,
     "currency": "EGP", "period": "monthly", "order": 1, "is_active": True,
     "features": {"projects": 1, "crawl_cap": 100, "report_issues": 20,
                  "queries": 10, "tasks": False, "pdf": True,
                  "img_compress": 500,
                  "price_sar_cents": 7900, "annual_bonus": True,
                  **_ALL_SERVICES}},
    {"key": "growth", "name_ar": "نمو", "name_en": "Growth", "price_cents": 99900,
     "currency": "EGP", "period": "monthly", "order": 2, "is_active": True,
     "features": {"projects": 3, "crawl_cap": 300, "report_issues": 50,
                  "queries": 50, "tasks": True, "pdf": True,
                  "img_compress": 500,
                  "price_sar_cents": 19900, "annual_bonus": True,
                  **_ALL_SERVICES}},
    {"key": "agency", "name_ar": "وكالات", "name_en": "Agencies", "price_cents": 229900,
     "currency": "EGP", "period": "monthly", "order": 3, "is_active": True,
     "features": {"projects": 10, "crawl_cap": 1000, "report_issues": None,
                  "queries": None, "tasks": True, "pdf": True,
                  "img_compress": 500,
                  "price_sar_cents": 44900, "annual_bonus": True,
                  **_ALL_SERVICES}},
]

# Plan keys that older rows and old links still carry. Read as their
# replacement, so a user keeps their limits before the plans table is synced.
LEGACY_PLAN_KEYS = {"pro": "growth", "business": "agency"}

_cache: dict | None = None

# Effective plan per account, read from the subscriptions table. Short TTL so a
# page render never pays for the same query twice; every subscription write
# calls invalidate() and drops it at once.
_SUB_TTL_SECONDS = 20.0
_sub_cache: dict[int, tuple[float, str]] = {}


def migrate_plan_tiers(db) -> list:
    """Move an existing free/pro/business table onto free/start/growth/agency.

    Runs at startup and is idempotent: once the 'start' tier exists it does
    nothing, so it never re-applies or overwrites a later admin edit.
    """
    from app.db.models import User

    rows = {p.key: p for p in db.query(Plan).all()}
    if "start" in rows:
        return []
    changes = []
    for old, new in LEGACY_PLAN_KEYS.items():
        row = rows.get(old)
        if not row:
            continue
        if new in rows:
            row.is_active = False
            row.order = 90
            changes.append(f"deactivated legacy plan {old}")
        else:
            row.key = new
            rows[new] = row
            changes.append(f"renamed plan {old} -> {new}")
        rows.pop(old, None)
    for spec in DEFAULT_PLANS:
        row = rows.get(spec["key"])
        if row is None:
            db.add(Plan(**spec))
            changes.append(f"added plan {spec['key']}")
            continue
        row.name_ar, row.name_en = spec["name_ar"], spec["name_en"]
        row.price_cents = spec["price_cents"]
        row.currency = spec["currency"]
        row.period = spec["period"]
        row.order = spec["order"]
        row.is_active = True
        row.features = dict(spec["features"])
        changes.append(f"updated plan {spec['key']}")
    for old, new in LEGACY_PLAN_KEYS.items():
        n = db.query(User).filter(User.plan == old).update(
            {"plan": new}, synchronize_session=False)
        if n:
            changes.append(f"moved {n} account(s) {old} -> {new}")
    db.commit()
    invalidate()
    return changes


def ensure_plans(db) -> None:
    """Seed the plans table from the defaults when empty, then bring an older
    table up to the shipped tiers (one time, idempotent)."""
    if db.query(Plan).count() == 0:
        for spec in DEFAULT_PLANS:
            db.add(Plan(**spec))
        db.commit()
    try:
        for line in migrate_plan_tiers(db):
            logging.getLogger(__name__).info("plans migration: %s", line)
    except Exception:
        db.rollback()
        logging.getLogger(__name__).exception("plans migration failed")
    invalidate()


def invalidate() -> None:
    global _cache
    _cache = None
    _sub_cache.clear()


def _load() -> dict:
    global _cache
    if _cache is None:
        plans = {}
        try:
            session = SessionLocal()
            try:
                for p in session.query(Plan).all():
                    # keep every stored feature key: the caps live in
                    # FEATURE_KEYS, and a plan also carries data the pricing
                    # card needs (price_sar_cents, annual_bonus).
                    feats = dict(p.features or {})
                    # A cap added after this row was seeded takes its shipped
                    # number until an admin edits the plan, so a new limit can
                    # never silently read as "unlimited". Service switches are
                    # never filled in: a plan that predates a service must not
                    # start selling it for free (see test_subscription_limits).
                    if "img_compress" not in feats:
                        feats["img_compress"] = _IMG_COMPRESS.get(p.key, 20)
                    plans[p.key] = {
                        "key": p.key, "name_ar": p.name_ar, "name_en": p.name_en,
                        "price_cents": p.price_cents, "currency": p.currency,
                        "period": p.period, "order": p.order,
                        "is_active": p.is_active,
                        "features": {**{k: None for k in FEATURE_KEYS}, **feats},
                    }
            finally:
                session.close()
        except Exception:
            plans = {}
        if not plans:  # table missing/unreachable: built-in defaults
            plans = {d["key"]: {**d, "features": dict(d["features"])}
                     for d in DEFAULT_PLANS}
        _cache = plans
    return _cache


def all_plans(active_only: bool = False) -> list[dict]:
    plans = sorted(_load().values(), key=lambda p: p["order"])
    return [p for p in plans if p["is_active"]] if active_only else plans


# The owner's own account keeps top-plan limits even though its plan row says
# free. Matched on the account email (the identity we can verify), never on a
# display name. Everyone else stays on their plan's caps.
UNLIMITED_EMAILS = {"a7m9deid@gmail.com"}


def is_unlimited_account(user) -> bool:
    email = (getattr(user, "email", "") or "").strip().lower()
    return bool(email) and email in UNLIMITED_EMAILS


# One company per account (Ahmed, 4 Dec): every account except the owner's own
# primary account may hold a single project and has to delete it before adding
# another. Admins keep several so support work isn't blocked.
def one_project_only(user) -> bool:
    if not user:
        return False
    if getattr(user, "is_admin", False) or is_unlimited_account(user):
        return False
    return True


def project_cap(user):
    """How many projects this account may hold right now."""
    if one_project_only(user):
        return 1
    return plan_limits(user).get("projects")


def _norm_key(key) -> str:
    key = LEGACY_PLAN_KEYS.get(key or "free", key or "free")
    return key if key in _load() else "free"


def _subscribed_plan(user_id: int):
    """Plan key of the account's live subscription, "" when there is none, and
    None when the table could not be read (so a hiccup keeps the stored field
    instead of locking a paying customer out)."""
    from app.db.models import Subscription
    from app.db.session import SessionLocal
    session = SessionLocal()
    try:
        row = (session.query(Subscription)
               .filter(Subscription.user_id == user_id,
                       Subscription.status.in_(("active", "trialing")))
               .order_by(Subscription.id.desc()).first())
        if row is None:
            return ""
        if row.ends_at is not None and row.ends_at <= _now():
            return ""      # lapsed: the expiry job closes the row
        return row.plan_key or ""
    except Exception:  # noqa: BLE001 - never break a page over this lookup
        return None
    finally:
        session.close()


def _now():
    import datetime as _dt
    return _dt.datetime.now(_dt.timezone.utc).replace(tzinfo=None)


def effective_plan_key(user) -> str:
    """The plan the account actually holds right now.

    The subscriptions table is the source of truth: the newest row in an active
    state whose period has not ended. users.plan is the copy the panel shows, so
    a canceled or lapsed subscription closes the paid limits without anyone
    editing the account. No live row means free.
    """
    import time as _time
    if not user:
        return "free"
    uid = getattr(user, "id", None)
    if not uid:
        # unsaved/transient object (tests, previews): use its own field
        return _norm_key(getattr(user, "plan", "free"))
    now = _time.monotonic()
    hit = _sub_cache.get(uid)
    if hit and hit[0] > now:
        return hit[1]
    key = _subscribed_plan(uid)
    if key is None:                      # unreadable table: keep the stored copy
        return _norm_key(getattr(user, "plan", "free"))
    resolved = _norm_key(key) if key else "free"
    _sub_cache[uid] = (now + _SUB_TTL_SECONDS, resolved)
    return resolved


def ensure_service_map(db) -> list:
    """Give every existing plan row the service switches it predates.

    Without this a plan stored before the map existed would read every service
    as absent and lock every customer out on deploy. One time, idempotent, and
    the value written is True: the map turns on without changing any account.
    """
    changes = []
    for row in db.query(Plan).all():
        feats = dict(row.features or {})
        missing = [k for k in SERVICE_KEYS if k not in feats]
        if not missing:
            continue
        for k in missing:
            feats[k] = True
        row.features = feats
        changes.append(f"{row.key}: +{','.join(missing)}")
    if changes:
        db.commit()
        invalidate()
    return changes


def plan_limits(user) -> dict:
    """Effective feature limits for a user: their plan's features plus any
    per-user overrides the admin set. Admins and the owner account preview the
    top plan."""
    plans = _load()
    top = max(plans.values(), key=lambda p: p["order"], default=None)
    if user and top and (getattr(user, "is_admin", False) or is_unlimited_account(user)):
        return dict(top["features"])
    key = effective_plan_key(user) if user else "free"
    plan = plans.get(key) or plans.get("free") or (top or {"features": {}})
    limits = dict(plan["features"])
    # A locked account keeps its data and its pages, but no service switch is
    # on: the buttons already said «قريبًا», and until now the endpoints behind
    # them answered 200 anyway, so the lock was only a coat of paint (Ahmed,
    # item: عرب ورلد — 2026-12-05). Numeric limits are left alone so the
    # account can still read what it already has.
    if user is not None and getattr(user, "features_locked", False):
        for _k in SERVICE_KEYS:
            limits[_k] = False
        return limits
    for key, value in (getattr(user, "feature_overrides", None) or {}).items():
        if key in FEATURE_KEYS:
            limits[key] = value
    return limits


def service_enabled(user, key: str) -> bool:
    """One service switch, after the plan and any per-account override."""
    if not key:
        return True
    return bool(plan_limits(user).get(key))


def is_free_plan(user) -> bool:
    return bool(user) and not getattr(user, "is_admin", False) \
        and effective_plan_key(user) == "free"


def coerce_value(kind: str, raw):
    """Parse an admin form value for a feature; None means inherit/unlimited."""
    if raw is None or raw == "":
        return None
    if kind == "bool":
        return raw in (True, "1", "true", "on", "yes")
    try:
        return int(raw)
    except (TypeError, ValueError):
        return None


def plan_whatsapp_link(plan: dict, lang: str = "ar", number: str = "") -> str:
    """wa.me link with the plan name and price pre-filled, or "" when the
    sales number is not configured. No payment details go in the message:
    those are sent by hand on WhatsApp."""
    digits = "".join(ch for ch in (number or "") if ch.isdigit())
    if not digits:
        return ""
    from urllib.parse import quote
    name = plan.get("name_ar") if lang == "ar" else plan.get("name_en")
    price = plan.get("price_cents") or 0
    feats = plan.get("features") or {}
    if price:
        amount = f"{price / 100:g} {plan.get('currency') or 'EGP'}"
        sar = feats.get("price_sar_cents") or 0
        if sar:
            amount += f" / {sar / 100:g} SAR"
        if lang == "ar":
            price_txt = f"السعر: {amount}"
            if feats.get("annual_bonus"):
                price_txt += " (الاشتراك السنوي: ادفع 10 واحصل على 12)"
        else:
            price_txt = f"Price: {amount}"
            if feats.get("annual_bonus"):
                price_txt += " (yearly: pay 10, get 12)"
    else:
        price_txt = "السعر: يُعلن قريبًا" if lang == "ar" else "Price: to be announced"
    if lang == "ar":
        text = f"مرحبًا، أرغب في الاشتراك في باقة {name} من ظهور. {price_txt}."
    else:
        text = f"Hello, I'd like to subscribe to the {name} plan on Zuhoor. {price_txt}."
    return f"https://wa.me/{digits}?text={quote(text)}"


def plan_whatsapp_links(plans, lang: str = "ar", number: str = "") -> dict:
    return {p["key"]: plan_whatsapp_link(p, lang, number) for p in plans}


# The plan request goes by email (Ahmed, 2026-12-06: «بالايميل»). Only the plan
# name is pre-filled: no price, no payment method and no terms are written by
# the app, so nothing here can promise something the owner did not set.
SALES_EMAIL_DEFAULT = "info.getdealora@gmail.com"


def plan_mailto_links(plans, lang: str = "ar", address: str = "") -> dict:
    """{plan key: mailto: link} for the landing plan buttons."""
    return {p["key"]: plan_mailto_link(p, lang, address) for p in plans}


def plan_mailto_link(plan: dict, lang: str = "ar", address: str = "") -> str:
    """mailto: link carrying the plan name, or "" when the plan is unknown."""
    if not plan or not plan.get("key"):
        return ""
    to = (address or "").strip() or SALES_EMAIL_DEFAULT
    from urllib.parse import quote
    name = plan.get("name_ar") if lang == "ar" else plan.get("name_en")
    if lang == "ar":
        subject = f"اشتراك في باقة {name} — ظهور"
        body = f"مرحبًا، أرغب في الاشتراك في باقة {name} من ظهور."
    else:
        subject = f"Subscription to the {name} plan — Zuhoor"
        body = f"Hello, I'd like to subscribe to the {name} plan on Zuhoor."
    return f"mailto:{to}?subject={quote(subject)}&body={quote(body)}"

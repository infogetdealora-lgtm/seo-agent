"""DB-backed subscription plans with per-user feature overrides.

Plans live in the `plans` table and are edited from the admin dashboard;
`plan_limits(user)` reads them through a small in-process cache (single-worker
deploy) and falls back to the built-in defaults when the table is not ready.
Feature keys are fixed; each is either an int cap (None = unlimited) or a bool.
"""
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
]
FEATURE_KEYS = [k for k, _ in FEATURE_DEFS]

DEFAULT_PLANS = [
    {"key": "free", "name_ar": "مجانية", "name_en": "Free", "price_cents": 0,
     "currency": "EGP", "period": "monthly", "order": 0, "is_active": True,
     "features": {"projects": 1, "crawl_cap": 25, "report_issues": 5,
                  "queries": 5, "tasks": False, "pdf": False}},
    {"key": "start", "name_ar": "بداية", "name_en": "Start", "price_cents": 39900,
     "currency": "EGP", "period": "monthly", "order": 1, "is_active": True,
     "features": {"projects": 1, "crawl_cap": 100, "report_issues": 20,
                  "queries": 10, "tasks": False, "pdf": True,
                  "price_sar_cents": 7900, "annual_bonus": True}},
    {"key": "growth", "name_ar": "نمو", "name_en": "Growth", "price_cents": 99900,
     "currency": "EGP", "period": "monthly", "order": 2, "is_active": True,
     "features": {"projects": 3, "crawl_cap": 300, "report_issues": 50,
                  "queries": 50, "tasks": True, "pdf": True,
                  "price_sar_cents": 19900, "annual_bonus": True}},
    {"key": "agency", "name_ar": "وكالات", "name_en": "Agencies", "price_cents": 229900,
     "currency": "EGP", "period": "monthly", "order": 3, "is_active": True,
     "features": {"projects": 10, "crawl_cap": 1000, "report_issues": None,
                  "queries": None, "tasks": True, "pdf": True,
                  "price_sar_cents": 44900, "annual_bonus": True}},
]

# Plan keys that older rows and old links still carry. Read as their
# replacement, so a user keeps their limits before the plans table is synced.
LEGACY_PLAN_KEYS = {"pro": "growth", "business": "agency"}

_cache: dict | None = None


def ensure_plans(db) -> None:
    """Seed the plans table from the defaults when empty."""
    if db.query(Plan).count() == 0:
        for spec in DEFAULT_PLANS:
            db.add(Plan(**spec))
        db.commit()
    invalidate()


def invalidate() -> None:
    global _cache
    _cache = None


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


def plan_limits(user) -> dict:
    """Effective feature limits for a user: their plan's features plus any
    per-user overrides the admin set. Admins and the owner account preview the
    top plan."""
    plans = _load()
    top = max(plans.values(), key=lambda p: p["order"], default=None)
    if user and top and (getattr(user, "is_admin", False) or is_unlimited_account(user)):
        return dict(top["features"])
    key = getattr(user, "plan", "free") or "free"
    key = LEGACY_PLAN_KEYS.get(key, key)
    plan = plans.get(key) or plans.get("free") or (top or {"features": {}})
    limits = dict(plan["features"])
    for key, value in (getattr(user, "feature_overrides", None) or {}).items():
        if key in FEATURE_KEYS:
            limits[key] = value
    return limits


def is_free_plan(user) -> bool:
    return bool(user) and not getattr(user, "is_admin", False) \
        and (getattr(user, "plan", "free") or "free") == "free"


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
        text = f"مرحبًا، عايز أشترك في باقة {name} من ظهور. {price_txt}."
    else:
        text = f"Hello, I'd like to subscribe to the {name} plan on Zuhoor. {price_txt}."
    return f"https://wa.me/{digits}?text={quote(text)}"


def plan_whatsapp_links(plans, lang: str = "ar", number: str = "") -> dict:
    return {p["key"]: plan_whatsapp_link(p, lang, number) for p in plans}

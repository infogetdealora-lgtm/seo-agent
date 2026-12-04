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
    {"key": "pro", "name_ar": "احترافية", "name_en": "Pro",
     "price_cents": 0, "currency": "EGP", "period": "monthly", "order": 1,
     "is_active": True,
     "features": {"projects": 5, "crawl_cap": 500, "report_issues": 50,
                  "queries": 20, "tasks": True, "pdf": True}},
    {"key": "business", "name_ar": "أعمال", "name_en": "Business",
     "price_cents": 0, "currency": "EGP", "period": "monthly", "order": 2,
     "is_active": True,
     "features": {"projects": 50, "crawl_cap": 1000, "report_issues": None,
                  "queries": None, "tasks": True, "pdf": True}},
]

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
                    feats = {k: p.features.get(k) for k in FEATURE_KEYS
                             if k in (p.features or {})}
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


def plan_limits(user) -> dict:
    """Effective feature limits for a user: their plan's features plus any
    per-user overrides the admin set. Admins and the owner account preview the
    top plan."""
    plans = _load()
    top = max(plans.values(), key=lambda p: p["order"], default=None)
    if user and top and (getattr(user, "is_admin", False) or is_unlimited_account(user)):
        return dict(top["features"])
    plan = plans.get(getattr(user, "plan", "free") or "free") \
        or plans.get("free") or (top or {"features": {}})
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

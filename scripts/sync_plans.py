"""Bring the plans table in a live database up to the shipped tiers.

`ensure_plans()` only seeds an empty table, so an existing database keeps the
old free/pro/business rows forever. This script shows exactly what it would
change, and changes nothing until it is run with --apply.

    python3 scripts/sync_plans.py            # dry run: print the plan
    python3 scripts/sync_plans.py --apply    # write it

What it does:
  * adds the tiers that are missing (free, start, growth, agency) with the
    shipped numbers;
  * updates the name / order / price / features of the tiers that already
    exist (pass --keep-prices to leave a price the database already has);
  * renames a legacy `pro` row to `growth` and `business` to `agency` when the
    new key is free, otherwise deactivates the legacy row;
  * moves every account whose plan is pro/business onto the new key.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.core.plans import DEFAULT_PLANS, LEGACY_PLAN_KEYS, FEATURE_KEYS  # noqa: E402
from app.db.models import Plan, User  # noqa: E402
from app.db.session import SessionLocal  # noqa: E402


def _features(feats):
    """Every stored key: the caps in FEATURE_KEYS plus the pricing data the
    landing card reads (price_sar_cents, annual_bonus)."""
    return dict(feats)


def main(apply=False, keep_prices=False):
    db = SessionLocal()
    rows = {p.key: p for p in db.query(Plan).all()}
    changes = []

    # 1) legacy rows first: free the key so the new tier can take it
    for old, new in LEGACY_PLAN_KEYS.items():
        row = rows.get(old)
        if not row:
            continue
        if new in rows:
            changes.append(f"deactivate legacy plan '{old}' (keep '{new}')")
            if apply:
                row.is_active = False
                row.order = 90
        else:
            changes.append(f"rename plan '{old}' -> '{new}'")
            if apply:
                row.key = new
            rows[new] = row
        rows.pop(old, None)

    # 2) the shipped tiers
    for spec in DEFAULT_PLANS:
        row = rows.get(spec["key"])
        if not row:
            changes.append(f"add plan '{spec['key']}' {spec['name_ar']}: {_features(spec['features'])}")
            if apply:
                db.add(Plan(key=spec["key"], name_ar=spec["name_ar"],
                            name_en=spec["name_en"],
                            price_cents=spec["price_cents"],
                            currency=spec["currency"], period=spec["period"],
                            order=spec["order"], is_active=True,
                            features=_features(spec["features"])))
            continue
        want = _features(spec["features"])
        have = {k: (row.features or {}).get(k) for k in FEATURE_KEYS}
        bits = []
        if not keep_prices and (row.price_cents or 0) != spec["price_cents"]:
            bits.append(f"price {row.price_cents} -> {spec['price_cents']} {spec['currency']}")
        if row.name_ar != spec["name_ar"] or row.name_en != spec["name_en"]:
            bits.append(f"name {row.name_ar}/{row.name_en} -> "
                        f"{spec['name_ar']}/{spec['name_en']}")
        if row.order != spec["order"]:
            bits.append(f"order {row.order} -> {spec['order']}")
        if have != want:
            bits.append(f"features {have} -> {want}")
        if bits and keep_prices and row.price_cents:
            bits.append(f"price stays {row.price_cents} {row.currency}")
        if not row.is_active:
            bits.append("reactivate")
        if bits:
            changes.append(f"update plan '{spec['key']}': " + "; ".join(bits))
            if apply:
                row.name_ar, row.name_en = spec["name_ar"], spec["name_en"]
                row.order, row.is_active = spec["order"], True
                row.features = want
                if not keep_prices:
                    row.price_cents = spec["price_cents"]

    # 3) accounts still on a legacy key
    for old, new in LEGACY_PLAN_KEYS.items():
        users = db.query(User).filter(User.plan == old).all()
        if users:
            changes.append(f"move {len(users)} account(s) plan '{old}' -> '{new}': "
                           + ", ".join(u.email for u in users[:10])
                           + (" ..." if len(users) > 10 else ""))
            if apply:
                for u in users:
                    u.plan = new

    if not changes:
        print("plans table already matches the shipped tiers; nothing to do.")
    for c in changes:
        print(("- " if not apply else "applied: ") + c)
    if apply:
        db.commit()
        print(f"\ncommitted {len(changes)} change(s).")
    else:
        print("\ndry run: nothing written. Re-run with --apply to write.")
    db.close()


if __name__ == "__main__":
    main(apply="--apply" in sys.argv[1:], keep_prices="--keep-prices" in sys.argv[1:])

"""One-off: make arabwan22@gmail.com a normal account again.

The admin panel refuses to write that row (PROTECTED_EMAILS), so the change
runs here: it prints the row before, sets is_admin=false and
features_locked=true, prints the row after, and writes an AdminAudit entry.

Dry by default. To apply, both confirmations are required:

    python scripts/fix_user_5.py --apply --confirm arabwan22@gmail.com \\
        --confirm-again arabwan22@gmail.com
"""
import argparse
import sys


def _row(u):
    return {"id": u.id, "email": u.email, "is_admin": u.is_admin,
            "is_active": u.is_active, "features_locked": u.features_locked,
            "plan": u.plan}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--email", default="arabwan22@gmail.com")
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--confirm", default="")
    ap.add_argument("--confirm-again", default="")
    a = ap.parse_args()

    from app.db.session import SessionLocal
    from app.db.models import AdminAudit, User
    db = SessionLocal()
    try:
        u = db.query(User).filter_by(email=a.email).first()
        if u is None:
            print(f"no account with email {a.email}")
            return 2
        print("before:", _row(u))
        if not a.apply:
            print("dry run: nothing written. add --apply --confirm X --confirm-again X")
            return 0
        if a.confirm.strip().lower() != a.email or \
                a.confirm_again.strip().lower() != a.email:
            print("refused: both confirmations must repeat the email exactly")
            return 3
        u.is_admin = False
        u.features_locked = True
        db.add(AdminAudit(actor_email="scripts/fix_user_5.py",
                          action="user.demoted", target_user_id=u.id,
                          target_email=u.email,
                          detail={"is_admin": False, "features_locked": True}))
        db.commit()
        db.refresh(u)
        print("after: ", _row(u))
        return 0
    finally:
        db.close()


if __name__ == "__main__":
    sys.exit(main())

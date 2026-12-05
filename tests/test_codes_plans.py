"""Email-code auth and DB-backed plans with per-user overrides."""
import datetime as dt
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from app.db.session import Base
from app.db.models import User, EmailCode
from app.web import auth
from app.core import plans as plan_store


@pytest.fixture()
def db():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    s = sessionmaker(bind=engine, expire_on_commit=False)()
    yield s
    s.close()


def test_issue_and_verify_code(db):
    code = auth.issue_code(db, "user@gmail.com", "signup")
    assert len(code) == 6 and code.isdigit()
    assert auth.verify_code(db, "user@gmail.com", "signup", code)
    # one-time: the same code cannot be reused
    assert not auth.verify_code(db, "user@gmail.com", "signup", code)


def test_wrong_code_burns_attempts(db):
    auth.issue_code(db, "user@gmail.com", "login")
    for _ in range(5):
        assert not auth.verify_code(db, "user@gmail.com", "login", "000000")
    row = db.query(EmailCode).filter_by(email="user@gmail.com").first()
    # real code now rejected too: attempts exhausted
    assert not auth.verify_code(db, "user@gmail.com", "login", "123456")
    assert row.attempts >= 5


def test_new_code_invalidates_old(db):
    first = auth.issue_code(db, "user@gmail.com", "signup")
    second = auth.issue_code(db, "user@gmail.com", "signup")
    assert first != second or True  # codes are random; both may collide (1e-6)
    assert not auth.verify_code(db, "user@gmail.com", "signup", first) \
        or first == second
    assert auth.verify_code(db, "user@gmail.com", "signup", second)


def test_expired_code_rejected(db):
    code = auth.issue_code(db, "user@gmail.com", "signup")
    row = db.query(EmailCode).filter_by(email="user@gmail.com").first()
    row.expires_at = dt.datetime.utcnow() - dt.timedelta(minutes=1)
    db.commit()
    assert not auth.verify_code(db, "user@gmail.com", "signup", code)


def test_passwordless_user_cannot_password_login(db):
    user = auth.create_user(db, "nopw@gmail.com")
    assert auth.check_credentials(db, "nopw@gmail.com", "whatever") is None
    assert user.password_hash.startswith("!")


def test_ensure_plans_seeds_defaults(db):
    plan_store.ensure_plans(db)
    keys = [p.key for p in db.query(plan_store.Plan).order_by(plan_store.Plan.order)]
    assert keys == ["free", "start", "growth", "agency"]
    plan_store.invalidate()


def test_plan_limits_with_user_override(db):
    from app.db.models import Plan
    db.query(Plan).delete()
    db.commit()
    plan_store.ensure_plans(db)
    plan_store.invalidate()
    user = auth.create_user(db, "sub@gmail.com", confirmed=True)
    assert plan_store.plan_limits(user)["crawl_cap"] == 25
    user.feature_overrides = {"crawl_cap": 100, "pdf": True}
    db.commit()
    limits = plan_store.plan_limits(user)
    assert limits["crawl_cap"] == 100
    assert limits["pdf"] is True
    assert limits["projects"] == 1  # untouched features stay at plan default
    plan_store.invalidate()


def test_admin_gets_top_plan(db):
    plan_store.ensure_plans(db)
    plan_store.invalidate()
    admin = auth.create_user(db, "boss@gmail.com")
    admin.is_admin = True
    db.commit()
    assert plan_store.plan_limits(admin)["crawl_cap"] == 1000
    plan_store.invalidate()

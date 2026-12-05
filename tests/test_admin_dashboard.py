"""Admin dashboard: access, CSRF, the table, subscriptions, the audit trail.

Every check here measures the real routes, not a helper: the panel's promise
is that a non-admin gets 403, that a write without the CSRF token changes
nothing, that every write leaves a row in the audit log, and that the two
protected accounts are never touched.
"""
import os

os.environ.setdefault("DATABASE_URL", "sqlite:////tmp/admin_dash_test.db")
os.environ.setdefault("SECRET_KEY", "test-secret-key")

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.main import app  # noqa: E402
from app.web import auth, csrf  # noqa: E402


def _client(user) -> TestClient:
    c = TestClient(app, follow_redirects=False)
    c.cookies.set("sa_session", auth._signer().dumps({"u": user.email}))
    c.cookies.set(csrf.COOKIE, csrf.token_for(user.email))
    return c


def _token(user) -> dict:
    return {"csrf_token": csrf.token_for(user.email)}


@pytest.fixture()
def env():
    from app.db.session import SessionLocal
    from app.db.models import User
    db = SessionLocal()
    made = []
    for email, extra in [
        ("dash-admin@zuhoor.dev", {"is_admin": True}),
        ("dash-plain@zuhoor.dev", {}),
        ("dash-second@zuhoor.dev", {"plan": "growth"}),
        ("a7m9deid@gmail.com", {"is_admin": True, "plan": "agency"}),
        ("arabwan22@gmail.com", {"plan": "growth"}),
    ]:
        u = db.query(User).filter_by(email=email).first()
        if not u:
            u = auth.create_user(db, email, "Passw0rd-x", confirmed=True)
        u.is_admin = extra.get("is_admin", False)
        u.plan = extra.get("plan", "free")
        u.is_active = True
        u.features_locked = False
        db.commit()
        made.append(u)
    admin, plain, second, prot1, prot2 = made
    ids = {"admin": admin.id, "plain": plain.id, "second": second.id,
           "prot1": prot1.id, "prot2": prot2.id}
    db.close()
    yield ids
    db = SessionLocal()
    for uid in ids.values():
        db.query(User).filter(User.id == uid).delete()
    db.commit()
    db.close()


def test_signed_out_goes_to_login_and_non_admin_gets_403(env):
    anon = TestClient(app, follow_redirects=False)
    r = anon.get("/admin")
    assert r.status_code == 303 and r.headers["location"].startswith("/login")
    assert anon.get("/admin/audit").headers["location"].startswith("/login")

    from app.db.session import SessionLocal
    from app.db.models import User
    db = SessionLocal()
    plain = db.get(User, env["plain"])
    db.close()
    c = _client(plain)
    for path in ("/admin", "/admin/audit", f"/admin/users/{env['second']}"):
        r = c.get(path)
        assert r.status_code == 403, path
        assert "403" in r.text


def test_write_without_csrf_token_changes_nothing(env):
    from app.db.session import SessionLocal
    from app.db.models import User
    db = SessionLocal()
    admin = db.get(User, env["admin"])
    before = db.get(User, env["second"]).plan
    db.close()

    c = _client(admin)
    c._csrf_off = True  # prove the refusal: no helper token may be injected
    # no token at all
    r = c.post(f"/admin/users/{env['second']}/plan", data={"plan": "free"})
    assert r.status_code == 403
    # a token that belongs to someone else
    other = csrf.token_for("someone-else@zuhoor.dev")
    r = c.post(f"/admin/users/{env['second']}/plan",
               data={"plan": "free", "csrf_token": other})
    assert r.status_code == 403
    # cookie missing, field present
    c2 = TestClient(app, follow_redirects=False)
    c2._csrf_off = True
    c2.cookies.set("sa_session", auth._signer().dumps({"u": admin.email}))
    r = c2.post(f"/admin/users/{env['second']}/plan",
                data={"plan": "free", "csrf_token": csrf.token_for(admin.email)})
    assert r.status_code == 403

    db = SessionLocal()
    assert db.get(User, env["second"]).plan == before
    db.close()


def test_dashboard_lists_filters_and_sorts(env):
    from app.db.session import SessionLocal
    from app.db.models import User
    db = SessionLocal()
    admin = db.get(User, env["admin"])
    db.close()
    c = _client(admin)

    r = c.get("/admin")
    assert r.status_code == 200
    assert "dash-plain@zuhoor.dev" in r.text and "dash-second@zuhoor.dev" in r.text
    # the filter form and the CSRF token travel with the page
    assert 'name="q"' in r.text and 'name="csrf_token"' in r.text
    assert csrf.COOKIE in r.headers.get("set-cookie", "")

    r = c.get("/admin?q=dash-second")
    assert "dash-second@zuhoor.dev" in r.text and "dash-plain@zuhoor.dev" not in r.text

    r = c.get("/admin?plan=growth&q=dash")
    assert "dash-second@zuhoor.dev" in r.text and "dash-plain@zuhoor.dev" not in r.text

    asc = c.get("/admin?q=dash&sort=email&dir=asc").text
    desc = c.get("/admin?q=dash&sort=email&dir=desc").text
    assert asc.index("dash-admin@zuhoor.dev") < asc.index("dash-second@zuhoor.dev")
    assert desc.index("dash-second@zuhoor.dev") < desc.index("dash-admin@zuhoor.dev")

    r = c.get("/admin?status=locked")
    assert r.status_code == 200


def test_no_password_hash_in_any_admin_page(env):
    from app.db.session import SessionLocal
    from app.db.models import User
    db = SessionLocal()
    admin = db.get(User, env["admin"])
    db.close()
    c = _client(admin)
    for path in ("/admin", f"/admin/users/{env['second']}", "/admin/audit"):
        html = c.get(path).text
        assert "pbkdf2" not in html
        assert "password_hash" not in html


def test_plan_change_updates_subscription_and_audit(env):
    from app.db.session import SessionLocal
    from app.db.models import AdminAudit, Subscription, User
    db = SessionLocal()
    admin = db.get(User, env["admin"])
    db.close()
    c = _client(admin)

    r = c.post(f"/admin/users/{env['second']}/plan",
               data={"plan": "agency", **_token(admin)})
    assert r.status_code == 303

    db = SessionLocal()
    user = db.get(User, env["second"])
    assert user.plan == "agency"
    sub = (db.query(Subscription).filter_by(user_id=env["second"], status="active")
           .order_by(Subscription.id.desc()).first())
    assert sub is not None and sub.plan_key == "agency" and sub.ends_at is not None
    row = (db.query(AdminAudit).filter_by(action="user.plan",
                                          target_user_id=env["second"])
           .order_by(AdminAudit.id.desc()).first())
    assert row is not None and row.actor_email == admin.email
    db.close()


def test_subscription_lifecycle_is_recorded(env):
    from app.db.session import SessionLocal
    from app.db.models import AdminAudit, Subscription, User
    db = SessionLocal()
    admin = db.get(User, env["admin"])
    db.close()
    c = _client(admin)
    base = f"/admin/users/{env['second']}/subscription"

    assert c.post(base, data={"action": "start", "plan": "start",
                              **_token(admin)}).status_code == 303
    assert c.post(base, data={"action": "upgrade", "plan": "growth",
                              **_token(admin)}).status_code == 303
    assert c.post(base, data={"action": "renew", "ends_at": "2027-06-30",
                              **_token(admin)}).status_code == 303
    assert c.post(base, data={"action": "cancel", **_token(admin)}).status_code == 303

    db = SessionLocal()
    subs = db.query(Subscription).filter_by(user_id=env["second"]).all()
    assert [s.status for s in subs][-1] == "canceled"
    assert subs[-1].canceled_at is not None
    actions = [r.action for r in db.query(AdminAudit)
               .filter_by(target_user_id=env["second"]).all()]
    for expected in ("subscription.start", "subscription.upgrade",
                     "subscription.renew", "subscription.cancel"):
        assert expected in actions, expected
    db.close()


def test_only_the_owner_is_read_only_in_the_panel(env):
    """arabwan22 left the protected list on 2026-12-05: he is an ordinary
    locked account now, and the owner is the one row nobody writes from here."""
    from app.db.session import SessionLocal
    from app.db.models import AdminAudit, User
    db = SessionLocal()
    admin = db.get(User, env["admin"])
    before = {uid: (db.get(User, uid).plan, db.get(User, uid).is_admin,
                    db.get(User, uid).is_active)
              for uid in (env["prot1"],)}
    db.close()
    c = _client(admin)
    for uid in (env["prot1"],):
        for path, data in [
            (f"/admin/users/{uid}/plan", {"plan": "free"}),
            (f"/admin/users/{uid}/super", {}),
            (f"/admin/users/{uid}/lock", {}),
            (f"/admin/users/{uid}/toggle", {}),
            (f"/admin/users/{uid}/subscription", {"action": "cancel"}),
            (f"/admin/users/{uid}/reset", {}),
        ]:
            r = c.post(path, data={**data, **_token(admin)})
            assert r.status_code == 303 and "protected" in r.headers["location"]
    db = SessionLocal()
    after = {uid: (db.get(User, uid).plan, db.get(User, uid).is_admin,
                   db.get(User, uid).is_active)
             for uid in (env["prot1"],)}
    assert before == after
    refusals = db.query(AdminAudit).filter_by(action="admin.refused").count()
    assert refusals >= 1
    db.close()


def test_creating_an_account_opens_a_subscription(env):
    from app.db.session import SessionLocal
    from app.db.models import Subscription, User
    db = SessionLocal()
    admin = db.get(User, env["admin"])
    db.close()
    c = _client(admin)
    email = "dash-created@zuhoor.dev"
    r = c.post("/admin/users/add", data={"email": email, "plan": "start",
                                         **_token(admin)})
    assert r.status_code == 303
    db = SessionLocal()
    user = db.query(User).filter_by(email=email).first()
    assert user is not None and user.plan == "start"
    sub = db.query(Subscription).filter_by(user_id=user.id).first()
    assert sub is not None and sub.plan_key == "start"
    # the new account can be removed again, and its trail survives
    r = c.post(f"/admin/users/{user.id}/delete", data=_token(admin))
    assert r.status_code == 303
    db.close()
    db = SessionLocal()
    assert db.query(User).filter_by(email=email).first() is None
    db.close()


def test_reset_code_is_issued_and_works(env):
    from app.db.session import SessionLocal
    from app.db.models import EmailCode, User
    db = SessionLocal()
    admin = db.get(User, env["admin"])
    db.close()
    c = _client(admin)
    r = c.post(f"/admin/users/{env['plain']}/reset", data=_token(admin))
    assert r.status_code == 303 and "saved=reset" in r.headers["location"]

    db = SessionLocal()
    assert db.query(EmailCode).filter_by(email="dash-plain@zuhoor.dev",
                                         purpose="reset").count() == 1
    code = auth.issue_code(db, "dash-plain@zuhoor.dev", "reset")
    db.close()
    r = TestClient(app, follow_redirects=False).post(
        "/reset-code", data={"email": "dash-plain@zuhoor.dev", "code": code,
                             "password": "Fresh12345", "password2": "Fresh12345"})
    assert r.status_code == 303 and r.headers["location"].startswith("/login")


def test_weak_password_does_not_burn_the_reset_code(env):
    from app.db.session import SessionLocal
    db = SessionLocal()
    code = auth.issue_code(db, "dash-plain@zuhoor.dev", "reset")
    db.close()
    cl = TestClient(app, follow_redirects=False)
    r = cl.post("/reset-code", data={"email": "dash-plain@zuhoor.dev", "code": code,
                                     "password": "weak", "password2": "weak"})
    assert r.headers["location"].endswith("err=weak")
    r = cl.post("/reset-code", data={"email": "dash-plain@zuhoor.dev", "code": code,
                                     "password": "Fresh12345", "password2": "Fresh12345"})
    assert r.headers["location"].startswith("/login")


def test_audit_page_lists_actions_and_filters(env):
    from app.db.session import SessionLocal
    from app.db.models import User
    db = SessionLocal()
    admin = db.get(User, env["admin"])
    db.close()
    c = _client(admin)
    c.post(f"/admin/users/{env['second']}/lock", data=_token(admin))
    r = c.get("/admin/audit")
    assert r.status_code == 200 and "user.lock" in r.text
    r = c.get("/admin/audit?action=user.lock&target=dash-second")
    assert r.status_code == 200 and "dash-second@zuhoor.dev" in r.text
    assert "dash-plain@zuhoor.dev" not in r.text

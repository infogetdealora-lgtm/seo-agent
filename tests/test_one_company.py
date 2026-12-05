"""One company per account (Ahmed, 4 Dec).

Every account except the owner's own primary account holds a single project
and has to delete it, data and all, before adding another. The rule sits on
top of the plan caps: a pro or business plan does not lift it.
"""
import os

os.environ.setdefault("DATABASE_URL", "sqlite:////tmp/one_company_test.db")
os.environ.setdefault("SECRET_KEY", "test-secret-key")
from fastapi.testclient import TestClient  # noqa: E402

import pytest  # noqa: E402
from app.main import app  # noqa: E402

client = TestClient(app)
PW = "Passw0rd-oc"


@pytest.fixture(autouse=True)
def _no_dns(monkeypatch):
    import app.core.netguard as netguard
    monkeypatch.setattr(netguard, "url_check", lambda url: None)


def _user(email="oc-a@zuhoor.dev", plan="free", is_admin=False):
    from app.core import plans as plan_store
    from app.db.models import Plan, Project
    from app.db.session import SessionLocal
    from app.web import auth

    email = email.lower()
    db = SessionLocal()
    db.query(Plan).delete()
    db.commit()
    plan_store.ensure_plans(db)
    plan_store.invalidate()
    user = db.query(auth.User).filter_by(email=email).first()
    if not user:
        user = auth.create_user(db, email, PW, confirmed=True)
    user.plan = plan
    user.is_admin = is_admin
    # the test DB outlives a run and other test modules reuse these accounts
    user.password_hash = auth.hash_password(PW)
    db.query(Project).filter_by(user_id=user.id).delete()
    db.commit()
    uid = user.id
    db.close()
    client.post("/login", data={"email": email, "password": PW})
    return uid


def _add(name):
    return client.post("/projects",
                       data={"name": name, "base_url": f"https://{name}.test",
                             "platform": "generic"},
                       follow_redirects=False)


def _count(uid):
    from app.db.models import Project
    from app.db.session import SessionLocal
    db = SessionLocal()
    n = db.query(Project).filter_by(user_id=uid).count()
    db.close()
    return n


def test_free_account_is_blocked_with_the_company_notice():
    uid = _user()
    assert "one_company" not in _add("c1").headers["location"]
    second = _add("c2")
    assert second.status_code == 303
    assert "notice=one_company" in second.headers["location"]
    assert _count(uid) == 1


def test_paid_plan_does_not_lift_the_rule():
    uid = _user("oc-pro@zuhoor.dev", plan="pro")
    assert _add("p1").status_code == 303
    blocked = _add("p2")
    assert "notice=one_company" in blocked.headers["location"]
    assert _count(uid) == 1


def test_owner_account_is_exempt():
    uid = _user("a7m9deid@gmail.com", plan="pro")
    for name in ("own1", "own2", "own3"):
        assert "one_company" not in _add(name).headers["location"]
    assert _count(uid) == 3


def test_admin_is_exempt():
    uid = _user("oc-admin@zuhoor.dev", plan="free", is_admin=True)
    for name in ("ad1", "ad2"):
        assert "one_company" not in _add(name).headers["location"]
    assert _count(uid) == 2


def test_projects_page_banner_has_no_delete_button():
    _user("oc-page@zuhoor.dev")
    _add("page1")
    html = client.get("/").text
    assert 'id="one-company"' in html
    banner = html.split('id="one-company"')[1].split("</div>")[0]
    # the rule blocks adding only: the banner never deletes anything itself
    assert "<button" not in banner
    assert "زر الحذف على المشروع" in banner
    # the per-row delete control is still there
    from app.db.models import Project
    from app.db.session import SessionLocal
    from app.web import auth
    db = SessionLocal()
    u = db.query(auth.User).filter_by(email="oc-page@zuhoor.dev").one()
    pid = db.query(Project).filter_by(user_id=u.id).one().id
    db.close()
    assert f'class="proj-del" data-pid="{pid}"' in html


def test_banner_counts_the_existing_companies():
    """A normal account that already holds several companies (rows from before
    the rule) is told the count, and still gets no delete button."""
    uid = _user("oc-many@zuhoor.dev")
    from app.db.models import Project
    from app.db.session import SessionLocal
    db = SessionLocal()
    for i in range(3):
        db.add(Project(name=f"m{i}", base_url=f"https://m{i}.test",
                       platform="generic", user_id=uid))
    db.commit()
    db.close()
    html = client.get("/").text
    banner = html.split('id="one-company"')[1].split("</div>")[0]
    assert "3 شركات" in banner
    assert "<button" not in banner
    # adding a fourth is still blocked
    assert "notice=one_company" in _add("m4").headers["location"]


def test_delete_then_add_works():
    uid = _user("oc-flow@zuhoor.dev")
    _add("f1")
    from app.db.models import Project
    from app.db.session import SessionLocal
    db = SessionLocal()
    pid = db.query(Project).filter_by(user_id=uid).one().id
    db.close()
    assert client.post(f"/projects/{pid}/delete",
                       follow_redirects=False).status_code == 303
    assert _count(uid) == 0
    assert "one_company" not in _add("f2").headers["location"]
    assert _count(uid) == 1


def test_project_cap_helper():
    from app.core import plans as plan_store

    class U:
        def __init__(self, email, plan, admin=False):
            self.email, self.plan, self.is_admin = email, plan, admin
            self.feature_overrides = None

    assert plan_store.project_cap(U("x@y.dev", "pro")) == 1
    assert plan_store.project_cap(U("x@y.dev", "business")) == 1
    assert plan_store.project_cap(U("a7m9deid@gmail.com", "pro")) == 10
    assert plan_store.project_cap(U("x@y.dev", "free", admin=True)) == 10

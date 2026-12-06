"""Old links must not 404 (UX review 2026-12-06, item 5).

/dashboard was the summary screen before the projects list took its place; the
page now lives at /projects/<id>/dashboard. A bare /dashboard has no project in
it, so it lands where the user can pick one, and an owner of exactly one
project goes straight to the dashboard the old link meant.
"""
import os

os.environ.setdefault("DATABASE_URL", "sqlite:////tmp/legacy_redirect_test.db")
os.environ.setdefault("SECRET_KEY", "test-secret-key")
from fastapi.testclient import TestClient  # noqa: E402

from app.main import app  # noqa: E402

client = TestClient(app)


def _user(email, projects):
    from app.db.models import Project
    from app.db.session import SessionLocal
    from app.web import auth

    db = SessionLocal()
    user = db.query(auth.User).filter_by(email=email).first()
    if not user:
        user = auth.create_user(db, email, "Passw0rd-legacy", confirmed=True)
    # the sqlite file survives between runs: start from a clean slate so the
    # "exactly one project" case is really one project.
    db.query(Project).filter_by(user_id=user.id).delete()
    db.commit()
    pids = []
    for i in range(projects):
        p = Project(user_id=user.id, name=f"lg{i}", base_url=f"https://lg{i}.test")
        db.add(p)
        db.commit()
        db.refresh(p)
        pids.append(p.id)
    db.close()
    return email, pids


def test_dashboard_goes_to_the_only_project():
    email, pids = _user("lg-one@zuhoor.dev", 1)
    client.post("/login", data={"email": email, "password": "Passw0rd-legacy"})
    r = client.get("/dashboard", follow_redirects=False)
    assert r.status_code == 303, r.status_code
    assert r.headers["location"] == f"/projects/{pids[0]}/dashboard"


def test_dashboard_with_more_than_one_project_opens_the_newest_one():
    """Two projects is not "no project": the old link opens the one the person
    was working on last, not the picker (parent, 2026-12-06)."""
    email, pids = _user("lg-many@zuhoor.dev", 2)
    client.post("/login", data={"email": email, "password": "Passw0rd-legacy"})
    r = client.get("/dashboard", follow_redirects=False)
    assert r.status_code == 303
    assert r.headers["location"] == f"/projects/{pids[-1]}/dashboard"


def test_dashboard_with_no_project_still_lands_on_the_list():
    email, _ = _user("lg-none@zuhoor.dev", 0)
    client.post("/login", data={"email": email, "password": "Passw0rd-legacy"})
    r = client.get("/dashboard", follow_redirects=False)
    assert r.status_code == 303
    assert r.headers["location"] == "/"


def test_dashboard_signed_out_keeps_the_next_hop():
    r = TestClient(app).get("/dashboard", follow_redirects=False)
    assert r.status_code == 303
    assert r.headers["location"].startswith("/login?next=")
    assert "%2Fdashboard" in r.headers["location"]


def test_issues_redirects_like_dashboard():
    email, pids = _user("lg-issues@zuhoor.dev", 1)
    client.post("/login", data={"email": email, "password": "Passw0rd-legacy"})
    r = client.get("/issues", follow_redirects=False)
    assert r.status_code == 303
    assert r.headers["location"] == f"/projects/{pids[0]}/issues"


def test_account_goes_to_settings():
    email, _ = _user("lg-acct@zuhoor.dev", 1)
    client.post("/login", data={"email": email, "password": "Passw0rd-legacy"})
    r = client.get("/account", follow_redirects=False)
    assert r.status_code == 303
    assert r.headers["location"] == "/settings/account"

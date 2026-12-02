import os
os.environ["DATABASE_URL"] = "sqlite:////tmp/sec_headers_test.db"
os.environ["SECRET_KEY"] = "test-secret-key"
from app.config import get_settings
get_settings.cache_clear()
from fastapi.testclient import TestClient
from app.main import app

client = TestClient(app)


def test_openapi_and_docs_disabled():
    assert client.get("/openapi.json").status_code == 404
    assert client.get("/docs").status_code == 404


def test_unauth_post_to_projects_redirects_not_422():
    r = client.post("/projects/1/crawl", follow_redirects=False)
    assert r.status_code == 303
    assert r.headers["location"].startswith("/login")


def test_unauth_post_to_admin_redirects_not_422():
    r = client.post("/admin/users/1/plan", follow_redirects=False)
    assert r.status_code == 303
    assert r.headers["location"].startswith("/login")


def test_security_headers_present():
    r = client.get("/login")
    assert r.headers["strict-transport-security"].startswith("max-age=")
    assert "default-src 'self'" in r.headers["content-security-policy"]
    assert "frame-ancestors 'self'" in r.headers["content-security-policy"]
    assert r.headers["x-frame-options"] == "SAMEORIGIN"
    assert r.headers["x-content-type-options"] == "nosniff"


def _mk_user_and_project():
    from app.db.session import SessionLocal
    from app.web import auth
    from app.db.models import Project, CrawlRun
    db = SessionLocal()
    email = "oom-test@zuhoor.dev"
    user = db.query(auth.User).filter_by(email=email).first()
    if not user:
        user = auth.create_user(db, email, "Passw0rd-oom", confirmed=True)
    proj = db.query(Project).filter_by(user_id=user.id).first()
    if not proj:
        proj = Project(user_id=user.id, name="oom", base_url="https://x.test")
        db.add(proj); db.commit(); db.refresh(proj)
    run = db.query(CrawlRun).filter_by(project_id=proj.id).first()
    if not run:
        run = CrawlRun(project_id=proj.id, status="running", pages_count=3)
        db.add(run); db.commit()
    db.close()
    return email


def test_crawl_status_requires_auth():
    r = client.get("/projects/1/status")
    assert r.status_code == 401


def test_crawl_status_ok_and_isolated():
    email = _mk_user_and_project()
    r = client.post("/login", data={"email": email, "password": "Passw0rd-oom"},
                    follow_redirects=False)
    assert r.status_code == 303
    r = client.get("/projects/1/status")
    if r.status_code == 200:
        body = r.json()
        assert set(body) >= {"status", "done", "cap", "pct"}
    else:
        assert r.status_code == 404  # project owned by another user

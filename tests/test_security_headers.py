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

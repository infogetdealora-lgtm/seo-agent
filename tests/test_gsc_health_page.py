"""Item 11 -> the Search Console settings page.

The page has to show the seven checks, and the one write it offers must refuse
a read-only grant and record what it changed when it does run.
"""
import os

os.environ.setdefault("DATABASE_URL", "sqlite:////tmp/gsc_health_page.db")
os.environ.setdefault("ENCRYPTION_KEY", "3rZ8kM0aWQ2yTn5vBc1xLp7dHs4jFg6uKe9oRi2tYq8=")

import json  # noqa: E402
import re  # noqa: E402

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

PROP = "https://shop.test/"
READ = "openid email https://www.googleapis.com/auth/webmasters.readonly"
WRITE = "openid email https://www.googleapis.com/auth/webmasters"


@pytest.fixture()
def site():
    from app.main import app
    from app.db.session import Base, engine, SessionLocal
    # Never drop the shared test database: another module's tests may still be
    # relying on their rows. Clean only this module's own account instead.
    Base.metadata.create_all(engine)
    from app.db.models import Connection, CrawlRun, GscFixLog, Issue, Project, User
    from app.core.crypto import encrypt_secret
    from app.web.auth import hash_password

    db = SessionLocal()
    for _u in db.query(User).filter_by(email="h@example.com").all():
        for _p in db.query(Project).filter_by(user_id=_u.id).all():
            _rids = [r.id for r in db.query(CrawlRun).filter_by(project_id=_p.id).all()]
            if _rids:
                db.query(Issue).filter(Issue.crawl_run_id.in_(_rids)).delete(
                    synchronize_session=False)
            db.query(GscFixLog).filter_by(project_id=_p.id).delete(synchronize_session=False)
            db.query(CrawlRun).filter_by(project_id=_p.id).delete(synchronize_session=False)
            db.query(Connection).filter_by(project_id=_p.id).delete(synchronize_session=False)
            db.query(Project).filter_by(id=_p.id).delete(synchronize_session=False)
        db.query(User).filter_by(id=_u.id).delete(synchronize_session=False)
    db.commit()
    db.add(User(email="h@example.com", password_hash=hash_password("Secret123!"),
                is_admin=True, email_confirmed=True))
    db.commit()
    user = db.query(User).filter_by(email="h@example.com").first()
    project = Project(user_id=user.id, name="Shop", base_url="https://shop.test",
                      default_language="ar", country="EG")
    db.add(project)
    db.commit()
    db.add(CrawlRun(project_id=project.id, status="done"))
    conn = Connection(project_id=project.id, type="gsc", status="active",
                      encrypted_credentials=encrypt_secret(json.dumps(
                          {"property": PROP, "scopes": READ, "refresh_token": "r",
                           "access_token": "a", "expires_at": "2099-01-01T00:00:00+00:00"})))
    db.add(conn)
    db.commit()
    pid = project.id
    db.close()

    c = TestClient(app)
    r = c.post("/login", data={"email": "h@example.com", "password": "Secret123!"},
               follow_redirects=False)
    assert r.status_code == 303
    c.pid = pid
    return c


def _csrf(client, path):
    html = client.get(path).text
    m = re.search(r'name="csrf_token" value="([^"]+)"', html)
    return m.group(1) if m else ""


def _fake_report():
    from app.core.gsc import fixer
    checks = fixer.run_all(property_url=PROP, sites=[PROP], probes=None,
                           robots={"status": 200, "blocks_all": False, "sitemaps": []},
                           sitemaps=[], scopes=READ, last_sync_at=None, sync_rows=0)
    return {"property": PROP, "probes": None, "robots": None, "sitemaps": [],
            "checks": checks, "summary": fixer.summarise(checks)}


def test_the_page_shows_all_seven_checks(site, monkeypatch):
    from app.core.gsc import health as health_mod
    monkeypatch.setattr(health_mod, "collect", lambda *a, **k: _fake_report())
    r = site.get(f"/projects/{site.pid}/gsc/health")
    assert r.status_code == 200
    for key in ("ownership", "coverage", "verification", "sitemap", "robots",
                "permission", "sync"):
        assert f"gsc.check.{key}" not in r.text          # keys are translated, not printed
    assert "Search Console" in r.text
    assert r.text.count("card") >= 7


def test_the_page_says_to_connect_first_when_there_is_no_connection(site):
    from app.db.models import Connection
    from app.db.session import SessionLocal
    db = SessionLocal()
    db.query(Connection).filter_by(project_id=site.pid, type="gsc").delete()
    db.commit()
    db.close()
    r = site.get(f"/projects/{site.pid}/gsc/health")
    assert r.status_code == 200 and "Search Console" in r.text


def test_a_read_only_grant_cannot_submit_a_sitemap(site):
    token = _csrf(site, f"/projects/{site.pid}/gsc/health")
    r = site.post(f"/projects/{site.pid}/gsc/health/sitemap",
                  data={"csrf_token": token, "sitemap_url": "https://shop.test/sitemap.xml"},
                  follow_redirects=False)
    assert r.status_code == 303
    assert r.headers["location"].endswith("?err=sitemap_scope")

    from app.db.models import GscFixLog
    from app.db.session import SessionLocal
    db = SessionLocal()
    assert db.query(GscFixLog).filter_by(project_id=site.pid).count() == 0
    db.close()


def test_the_write_grant_submits_and_logs_before_and_after(site, monkeypatch):
    from app.db.models import Connection
    from app.db.session import SessionLocal
    from app.core.crypto import encrypt_secret
    db = SessionLocal()
    conn = db.query(Connection).filter_by(project_id=site.pid, type="gsc").one()
    conn.encrypted_credentials = encrypt_secret(json.dumps(
        {"property": PROP, "scopes": WRITE, "refresh_token": "r",
         "access_token": "a", "expires_at": "2099-01-01T00:00:00+00:00"}))
    db.commit()
    db.close()

    from app.core.gsc import google as g
    state = {"submitted": []}

    def fake_list(token, site_url):
        return [{"path": p} for p in state["submitted"]]

    def fake_submit(token, site_url, url):
        state["submitted"].append(url)
        return {"ok": True, "status": 200}

    monkeypatch.setattr(g, "list_sitemaps", fake_list)
    monkeypatch.setattr(g, "submit_sitemap", fake_submit)

    token = _csrf(site, f"/projects/{site.pid}/gsc/health")
    r = site.post(f"/projects/{site.pid}/gsc/health/sitemap",
                  data={"csrf_token": token, "sitemap_url": "https://shop.test/sitemap.xml"},
                  follow_redirects=False)
    assert r.status_code == 303
    assert r.headers["location"].endswith("?applied=sitemap")
    assert state["submitted"] == ["https://shop.test/sitemap.xml"]

    from app.db.models import GscFixLog
    db = SessionLocal()
    log = db.query(GscFixLog).filter_by(project_id=site.pid).one()
    assert log.check == "sitemap" and log.status == "applied"
    assert log.before == "" and "sitemap.xml" in log.after
    db.close()

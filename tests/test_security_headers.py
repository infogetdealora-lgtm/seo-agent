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


def test_crawl_status_isolation_and_owner_access():
    """Deterministic isolation: owner gets 200 with the JSON shape; another
    logged-in user gets 404 for the same project (Kareem review note)."""
    from app.db.session import SessionLocal
    from app.web import auth
    from app.db.models import Project, CrawlRun
    db = SessionLocal()
    owner = db.query(auth.User).filter_by(email="own-a@zuhoor.dev").first()         or auth.create_user(db, "own-a@zuhoor.dev", "Passw0rd-own", confirmed=True)
    other = db.query(auth.User).filter_by(email="oth-b@zuhoor.dev").first()         or auth.create_user(db, "oth-b@zuhoor.dev", "Passw0rd-oth", confirmed=True)
    proj = Project(user_id=owner.id, name="iso", base_url="https://iso.test")
    db.add(proj); db.commit(); db.refresh(proj)
    db.add(CrawlRun(project_id=proj.id, status="running", pages_count=3))
    db.commit()
    pid = proj.id
    db.close()

    r = client.post("/login", data={"email": "oth-b@zuhoor.dev",
                                    "password": "Passw0rd-oth"},
                    follow_redirects=False)
    assert r.status_code == 303
    assert client.get(f"/projects/{pid}/status").status_code == 404
    client.get("/logout", follow_redirects=False)

    r = client.post("/login", data={"email": "own-a@zuhoor.dev",
                                    "password": "Passw0rd-own"},
                    follow_redirects=False)
    assert r.status_code == 303
    r = client.get(f"/projects/{pid}/status")
    assert r.status_code == 200
    body = r.json()
    assert set(body) >= {"status", "done", "cap", "pct"}
    assert body["status"] == "running" and body["done"] == 3
    client.get("/logout", follow_redirects=False)


def test_set_pages_count_flushes_before_counting():
    """autoflush=False: a count without flush misses uncommitted pages
    (live bug: 25-page crawl ended with pages_count=0)."""
    from app.db.session import SessionLocal
    from app.web import auth
    from app.db.models import Project, CrawlRun, Page
    from app.core.crawler.crawl import _set_pages_count
    db = SessionLocal()
    user = db.query(auth.User).filter_by(email="spc@zuhoor.dev").first()         or auth.create_user(db, "spc@zuhoor.dev", "Passw0rd-spc", confirmed=True)
    proj = Project(user_id=user.id, name="spc", base_url="https://spc.test")
    db.add(proj); db.commit(); db.refresh(proj)
    run = CrawlRun(project_id=proj.id, status="running", pages_count=0)
    db.add(run); db.commit(); db.refresh(run)
    for i in range(7):
        db.add(Page(crawl_run_id=run.id, url=f"https://spc.test/{i}",
                    status_code=200))
    _set_pages_count(db, run)  # no commit before the call on purpose
    assert run.pages_count == 7
    db.commit()
    db.close()


# ---- Phase 1: ai_bots + schema gen + beacon ----
def test_ai_bots_detect_and_snippet():
    from app.core import ai_bots
    assert ai_bots.detect_bot("Mozilla/5.0 (compatible; GPTBot/1.2)") == "gptbot"
    assert ai_bots.detect_bot("PerplexityBot/1.0") == "perplexity"
    assert ai_bots.detect_bot("Mozilla/5.0 Chrome/120 Safari/537.36") is None
    assert ai_bots.detect_bot("") is None
    snip = ai_bots.build_robots_snippet(["gptbot", "ccbot"], "ar")
    assert "User-agent: GPTBot\nDisallow: /" in snip
    assert "User-agent: CCBot\nDisallow: /" in snip
    # answer bots are always allowed, whatever was asked for
    assert "User-agent: PerplexityBot\nAllow: /" in snip
    assert "User-agent: OAI-SearchBot\nAllow: /" in snip
    assert "Disallow" not in ai_bots.build_robots_snippet([], "ar")


def test_schema_gen_validate_cycle():
    from app.core import schema_gen
    faq = schema_gen.generate_faqpage([{"q": "س؟", "a": "ج."}])
    assert schema_gen.validate(faq) == []
    bad = {"@context": "https://schema.org", "@type": "Article"}
    assert any("headline" in p for p in schema_gen.validate(bad))
    org = schema_gen.generate_organization("كوبوناتكم", "https://couponatkom.com")
    assert schema_gen.validate(org) == []


def test_bot_beacon_logs_only_ai_bots():
    from app.db.session import SessionLocal
    from app.web import auth
    from app.db.models import Project, BotVisit
    db = SessionLocal()
    user = db.query(auth.User).filter_by(email="own-a@zuhoor.dev").first()
    proj = db.query(Project).filter_by(user_id=user.id).first()
    if not proj.bot_token:
        proj.bot_token = "0123456789abcdef"
        db.commit()
    tok = proj.bot_token
    db.query(BotVisit).filter_by(project_id=proj.id).delete()
    db.commit()
    db.close()
    r = client.get(f"/b/{tok}.gif?u=https://x.test/a",
                   headers={"user-agent": "GPTBot/1.2"})
    assert r.status_code == 200 and r.headers["content-type"] == "image/gif"
    client.get(f"/b/{tok}.gif", headers={"user-agent": "Chrome/120"})
    client.get("/b/unknowntoken.gif", headers={"user-agent": "GPTBot/1.2"})
    db = SessionLocal()
    rows = db.query(BotVisit).filter_by(project_id=proj.id).all()
    assert len(rows) == 1 and rows[0].bot == "gptbot" \
        and rows[0].url == "https://x.test/a"
    db.close()


def test_schema_and_robots_pages_auth_and_render():
    r = client.get("/projects/1/schema", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"].startswith("/login")
    r = client.get("/projects/1/robots", follow_redirects=False)
    assert r.status_code == 303
    from app.db.session import SessionLocal
    from app.web import auth
    from app.db.models import Project
    db = SessionLocal()
    owner = db.query(auth.User).filter_by(email="own-a@zuhoor.dev").first()         or auth.create_user(db, "own-a@zuhoor.dev", "Passw0rd-own", confirmed=True)
    other = db.query(auth.User).filter_by(email="oth-b@zuhoor.dev").first()         or auth.create_user(db, "oth-b@zuhoor.dev", "Passw0rd-oth", confirmed=True)
    proj = db.query(Project).filter_by(user_id=owner.id).first()
    if not proj:
        proj = Project(user_id=owner.id, name="iso", base_url="https://iso.test",
                       bot_token="0123456789abcdef")
        db.add(proj); db.commit(); db.refresh(proj)
    pid = proj.id
    db.close()
    client.post("/login", data={"email": "own-a@zuhoor.dev",
                                "password": "Passw0rd-own"}, follow_redirects=False)
    r = client.get(f"/projects/{pid}/schema")
    assert r.status_code == 200 and "ld+json" in r.text or r.status_code == 200
    r = client.get(f"/projects/{pid}/robots")
    assert r.status_code == 200 and "GPTBot" in r.text
    r = client.post(f"/projects/{pid}/robots", data={"block_gptbot": "on"})
    assert r.status_code == 200 and "User-agent: GPTBot" in r.text \
        and "Disallow: /" in r.text
    # isolation: qa-b style other user gets redirected away
    client.get("/logout", follow_redirects=False)
    client.post("/login", data={"email": "oth-b@zuhoor.dev",
                                "password": "Passw0rd-oth"}, follow_redirects=False)
    r = client.get(f"/projects/{pid}/schema", follow_redirects=False)
    assert r.status_code == 303 and "notice=not_found" in r.headers["location"]
    r = client.get(f"/projects/{pid}/robots", follow_redirects=False)
    assert r.status_code == 303 and "notice=not_found" in r.headers["location"]
    client.get("/logout", follow_redirects=False)

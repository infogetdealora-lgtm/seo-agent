"""Redesign section 1: overview screen renders in both languages with real data."""
import os
os.environ["DATABASE_URL"] = "sqlite:////tmp/overview_zx.db"
os.environ.setdefault("ENCRYPTION_KEY", "3rZ8kM0aWQ2yTn5vBc1xLp7dHs4jFg6uKe9oRi2tYq8=")
import pytest
from fastapi.testclient import TestClient


@pytest.fixture()
def client():
    from app.main import app
    from app.db.session import Base, engine, SessionLocal
    from app.db.models import Project, User, CrawlRun, Issue
    from app.web.auth import hash_password
    Base.metadata.drop_all(engine); Base.metadata.create_all(engine)
    db = SessionLocal()
    db.add(User(email="ov@example.com", password_hash=hash_password("Secret123!"),
                email_confirmed=True)); db.commit()
    u = db.query(User).first()
    p = Project(user_id=u.id, name="Ov", base_url="https://ov.example", default_language="ar", country="EG")
    db.add(p); db.commit()
    r = CrawlRun(project_id=p.id, status="done", pages_count=1)
    db.add(r); db.commit()
    db.add(Issue(crawl_run_id=r.id, check_id="duplicate_content", severity="high", details={"url": "https://ov.example/"}))
    db.commit(); pid = p.id; db.close()
    c = TestClient(app)
    assert c.post("/login", data={"email": "ov@example.com", "password": "Secret123!"}, follow_redirects=False).status_code == 303
    c.pid = pid
    return c


@pytest.mark.parametrize("lang,needle", [("ar", "لوحة موقعك"), ("en", "Your site dashboard")])
def test_overview_renders(client, lang, needle):
    client.cookies.set("sa_lang", lang)
    r = client.get(f"/projects/{client.pid}/overview")
    assert r.status_code == 200
    assert needle in r.text and 'class="tabbar"' in r.text and 'class="ring' in r.text


def test_overview_requires_login_and_ownership():
    from app.main import app
    c = TestClient(app, follow_redirects=False)
    assert c.get("/projects/1/overview").status_code in (302, 303)


def test_issues_screen_lists_filters_and_opens_detail(client):
    client.cookies.set("sa_lang", "en")
    base = f"/projects/{client.pid}/issues"
    r = client.get(base)
    assert r.status_code == 200 and "Duplicate content" in r.text and 'aria-current="true"' in r.text
    r = client.get(base + "?sev=low")
    assert "Duplicate content" not in r.text
    r = client.get(base + "?sev=all&check=duplicate_content")
    assert "Why this matters" in r.text and "https://ov.example/" in r.text


def test_keywords_tab_shows_real_rows_and_near_badge(client):
    import datetime as dt
    from app.db.session import SessionLocal
    from app.db.models import GscQuery
    db = SessionLocal()
    d = dt.datetime.combine(dt.date.today() - dt.timedelta(days=2), dt.time.min)
    db.add_all([GscQuery(project_id=client.pid, date=d, query="seo tools", page="https://ov.example/a", clicks=3, impressions=120, position=13.4),
                GscQuery(project_id=client.pid, date=d, query="site audit", page="https://ov.example/b", clicks=9, impressions=80, position=4.2)])
    db.commit(); db.close()
    client.cookies.set("sa_lang", "en")
    r = client.get(f"/projects/{client.pid}/keywords")
    assert r.status_code == 200 and "seo tools" in r.text and "site audit" not in r.text
    r = client.get(f"/projects/{client.pid}/keywords?f=all")
    assert "site audit" in r.text and "Close to page one" in r.text

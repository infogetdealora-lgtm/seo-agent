"""A link to a page keeps its destination through the sign-in (parent, 2026-12-05).

Opening a report URL while signed out used to land on the home page after
login, which reads as "the report is broken".
"""
import os

os.environ.setdefault("DATABASE_URL", "sqlite:////tmp/login_next.db")
os.environ.setdefault("SECRET_KEY", "test-secret-key")
from fastapi.testclient import TestClient  # noqa: E402

from app.main import app  # noqa: E402
from app.web import auth  # noqa: E402
from app.web.routes import safe_next  # noqa: E402

client = TestClient(app)


def _user():
    from app.db.session import SessionLocal
    db = SessionLocal()
    if not db.query(auth.User).filter_by(email="next@zuhoor.dev").first():
        auth.create_user(db, "next@zuhoor.dev", "Passw0rd-next", confirmed=True)
    db.close()


def test_signed_out_page_keeps_its_destination_in_the_login_link():
    r = client.get("/projects/1/report", follow_redirects=False)
    assert r.status_code == 303
    loc = r.headers["location"]
    assert loc.startswith("/login?next=")
    assert "%2Fprojects%2F1%2Freport" in loc


def test_login_returns_to_the_requested_page():
    _user()
    r = client.post("/login", data={"email": "next@zuhoor.dev",
                                    "password": "Passw0rd-next",
                                    "next_url": "/projects/1/report"},
                    follow_redirects=False)
    assert r.status_code == 303
    assert r.headers["location"] == "/projects/1/report"


def test_only_a_local_path_is_honoured():
    _user()
    for bad in ("https://evil.example/x", "//evil.example", "/\\evil", "", "login"):
        assert safe_next(bad) == "/"
    assert safe_next("/projects/3/report?a=1") == "/projects/3/report?a=1"
    r = client.post("/login", data={"email": "next@zuhoor.dev",
                                    "password": "Passw0rd-next",
                                    "next_url": "https://evil.example/x"},
                    follow_redirects=False)
    assert r.headers["location"] == "/"


def test_the_form_carries_the_destination():
    r = client.get("/login?next=/projects/9/report")
    assert r.status_code == 200
    assert 'name="next_url" value="/projects/9/report"' in r.text


def test_report_page_renders_for_a_project_with_a_finished_crawl():
    """The route itself: 500 pages and thousands of issues must not hang."""
    import datetime as dt
    from app.db.session import SessionLocal
    from app.db.models import CrawlRun, Issue, Page, Project, User
    _user()
    db = SessionLocal()
    u = db.query(User).filter_by(email="next@zuhoor.dev").first()
    p = Project(user_id=u.id, name="Report test", base_url="https://rep.test")
    db.add(p)
    db.commit()
    run = CrawlRun(project_id=p.id, status="done", pages_count=500,
                   finished_at=dt.datetime.utcnow())
    db.add(run)
    db.commit()
    pages = [Page(crawl_run_id=run.id, url=f"https://rep.test/p/{i}") for i in range(50)]
    db.add_all(pages)
    db.commit()
    db.add_all([Issue(crawl_run_id=run.id, page_id=pages[i % 50].id,
                      check_id="meta_long", severity="medium", details={})
                for i in range(400)])
    db.commit()
    pid = p.id
    db.close()
    client.post("/login", data={"email": "next@zuhoor.dev", "password": "Passw0rd-next"})
    r = client.get(f"/projects/{pid}/report")
    assert r.status_code == 200
    assert "meta_long" in r.text or "ميتا" in r.text

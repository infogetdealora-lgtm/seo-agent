"""Change review page: renders, enforces the approve-before-apply rule, exports CSV."""
import os

os.environ.setdefault("DATABASE_URL", "sqlite:////tmp/sec_headers_test.db")
os.environ.setdefault("SECRET_KEY", "test-secret-key")
from fastapi.testclient import TestClient  # noqa: E402

from app.main import app  # noqa: E402

client = TestClient(app)


def _setup(email="chg-a@zuhoor.dev"):
    from app.db.models import Change, Project
    from app.db.session import SessionLocal
    from app.web import auth

    db = SessionLocal()
    user = db.query(auth.User).filter_by(email=email).first()
    if not user:
        user = auth.create_user(db, email, "Passw0rd-chg", confirmed=True)
    proj = Project(user_id=user.id, name="chg", base_url="https://chg.test")
    db.add(proj)
    db.commit()
    db.refresh(proj)
    ch = Change(project_id=proj.id, entity_type="post", entity_id="7",
                field="title", before="Old", after="New", reason_ar="طويل",
                status="proposed")
    db.add(ch)
    db.commit()
    cid, pid = ch.id, proj.id
    db.close()
    return email, pid, cid


def test_changes_page_renders():
    email, pid, _ = _setup()
    client.post("/login", data={"email": email, "password": "Passw0rd-chg"})
    r = client.get(f"/projects/{pid}/changes")
    assert r.status_code == 200
    body = r.text
    assert "New" in body and "Old" in body
    assert "changes" in r.request.url.path


def test_approve_then_csv():
    email, pid, cid = _setup("chg-b@zuhoor.dev")
    client.post("/login", data={"email": email, "password": "Passw0rd-chg"})
    r = client.post(f"/projects/{pid}/changes/{cid}/approve", follow_redirects=False)
    assert r.status_code == 303
    assert "notice=approved" in r.headers["location"]

    from app.db.session import SessionLocal
    from app.db.models import Change

    db = SessionLocal()
    row = db.query(Change).filter_by(id=cid).first()
    assert row.status == "approved"
    db.close()

    csv_r = client.get(f"/projects/{pid}/changes.csv")
    assert csv_r.status_code == 200
    assert "text/csv" in csv_r.headers["content-type"]
    assert "New" in csv_r.text


def test_apply_without_write_api_reports_failure():
    """No connection stored -> manual connector refuses, the row stays approved."""
    email, pid, cid = _setup("chg-c@zuhoor.dev")
    client.post("/login", data={"email": email, "password": "Passw0rd-chg"})
    client.post(f"/projects/{pid}/changes/{cid}/approve", follow_redirects=False)
    r = client.post(f"/projects/{pid}/changes/{cid}/apply", follow_redirects=False)
    assert r.status_code == 303
    assert "notice=apply_failed" in r.headers["location"]

    from app.db.session import SessionLocal
    from app.db.models import Change

    db = SessionLocal()
    assert db.query(Change).filter_by(id=cid).first().status == "approved"
    db.close()


def test_changes_page_requires_login():
    anon = TestClient(app)  # no cookies from the tests above
    r = anon.get("/projects/1/changes", follow_redirects=False)
    assert r.status_code == 303
    assert r.headers["location"].startswith("/login")


def test_propose_alt_from_last_crawl():
    """The page offers a button that turns images-without-alt into proposals."""
    from app.db.models import CrawlRun, Page

    email, pid, _ = _setup("chg-d@zuhoor.dev")
    from app.db.session import SessionLocal

    db = SessionLocal()
    run = CrawlRun(project_id=pid, status="done", pages_count=1)
    db.add(run); db.commit(); db.refresh(run)
    db.add(Page(crawl_run_id=run.id, url="https://chg.test/a", title="عنوان الصفحة",
                extras={"images_missing_alt": [
                    {"src": "https://chg.test/img/hero-800.jpg",
                     "caption": "حذاء جري أصفر"}]}))
    db.commit(); db.close()

    client.post("/login", data={"email": email, "password": "Passw0rd-chg"})
    r = client.post(f"/projects/{pid}/changes/propose-alt", follow_redirects=False)
    assert r.status_code == 303
    assert "notice=alt_proposed" in r.headers["location"]

    page = client.get(f"/projects/{pid}/changes")
    assert page.status_code == 200
    assert "hero" in page.text and "حذاء جري أصفر" in page.text
    # the counts ride back on the redirect and the page prints the source mix
    report = client.get(r.headers["location"])
    assert report.status_code == 200
    assert "تعليق أسفل الصورة 1" in report.text


def test_propose_alt_without_crawl_says_so():
    email, pid, _ = _setup("chg-e@zuhoor.dev")
    client.post("/login", data={"email": email, "password": "Passw0rd-chg"})
    r = client.post(f"/projects/{pid}/changes/propose-alt", follow_redirects=False)
    assert r.status_code == 303
    assert "notice=no_crawl" in r.headers["location"]


def test_inline_image_change_shows_a_label_not_the_base64_id():
    """The chip must not print a data: URI: it widened the page on a phone."""
    from app.db.models import Change, Project
    from app.db.session import SessionLocal
    from app.web import auth

    email = "chg-inline@zuhoor.dev"
    db = SessionLocal()
    user = db.query(auth.User).filter_by(email=email).first()
    if not user:
        user = auth.create_user(db, email, "Passw0rd-chg", confirmed=True)
    proj = Project(user_id=user.id, name="chg-inline", base_url="https://chg2.test")
    db.add(proj)
    db.commit()
    db.refresh(proj)
    db.add(Change(project_id=proj.id, entity_type="image",
                  entity_id="data:image/svg+xml;base64,PHN2ZyB4bWxucz0i",
                  field="alt", before="", after="ctk logo", reason_ar="بلا نص بديل",
                  status="proposed"))
    db.commit()
    pid = proj.id
    db.close()

    client.post("/login", data={"email": email, "password": "Passw0rd-chg"})
    body = client.get(f"/projects/{pid}/changes").text
    assert "base64" not in body
    assert "صورة مقترحة" in body

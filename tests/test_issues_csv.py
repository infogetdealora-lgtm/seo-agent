"""CSV export: every issue of one check, with its page URL and details."""
import os

os.environ["DATABASE_URL"] = "sqlite:////tmp/issues_csv.db"

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402


@pytest.fixture()
def client():
    from app.main import app
    from app.db.session import Base, engine, SessionLocal
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    from app.db.models import Project, User, CrawlRun, Page, Issue
    from app.web.auth import hash_password

    db = SessionLocal()
    db.add(User(email="icsv@example.com", password_hash=hash_password("Secret123!"),
                is_admin=True, email_confirmed=True))
    db.commit()
    user = db.query(User).filter_by(email="icsv@example.com").first()
    p = Project(user_id=user.id, name="ICSV", base_url="https://example.com",
                default_language="ar", country="EG")
    db.add(p)
    db.commit()
    run = CrawlRun(project_id=p.id, status="done")
    db.add(run)
    db.commit()
    pa = Page(crawl_run_id=run.id, url="https://example.com/a", status_code=200)
    pb = Page(crawl_run_id=run.id, url="https://example.com/b", status_code=200)
    db.add_all([pa, pb])
    db.commit()
    db.add_all([
        Issue(crawl_run_id=run.id, page_id=pa.id, check_id="schema_generic_only",
              severity="medium", details={"url": "https://example.com/a",
                                          "types": ["WebPage"], "n": 2}),
        Issue(crawl_run_id=run.id, page_id=pb.id, check_id="schema_generic_only",
              severity="medium", details={"url": "https://example.com/b"}),
        Issue(crawl_run_id=run.id, page_id=pb.id, check_id="images_without_alt",
              severity="low", details={"url": "https://example.com/b", "count": 7}),
    ])
    db.commit()
    pid = p.id
    db.close()

    c = TestClient(app)
    r = c.post("/login", data={"email": "icsv@example.com", "password": "Secret123!"},
               follow_redirects=False)
    assert r.status_code == 303
    c.pid = pid
    return c


def test_one_check_only(client):
    r = client.get(f"/projects/{client.pid}/export/issues/schema_generic_only.csv")
    assert r.status_code == 200
    assert "text/csv" in r.headers["content-type"]
    assert "attachment" in r.headers["content-disposition"]
    body = r.text.lstrip("\ufeff")
    lines = [ln for ln in body.splitlines() if ln.strip()]
    assert lines[0] == "page_url,severity,check_id,details,details_json"
    assert len(lines) == 3  # header + the two schema rows, no images row
    assert all("schema_generic_only" in ln for ln in lines[1:])
    assert lines[1].startswith("https://example.com/a,medium,schema_generic_only,")
    # details carry the check's own keys, url not duplicated into the text col
    assert "types=WebPage" in lines[1] and "n=2" in lines[1]
    assert "details_json" not in lines[1].split(",")[3]


def test_unknown_check_is_empty_but_valid(client):
    r = client.get(f"/projects/{client.pid}/export/issues/no_such_check.csv")
    assert r.status_code == 200
    lines = [ln for ln in r.text.lstrip("\ufeff").splitlines() if ln.strip()]
    assert lines == ["page_url,severity,check_id,details,details_json"]


def test_requires_owner(client):
    from app.db.session import SessionLocal
    from app.db.models import Project, User
    db = SessionLocal()
    db.add(User(email="other@example.com", password_hash="x", email_confirmed=True))
    db.commit()
    other = db.query(User).filter_by(email="other@example.com").first()
    p2 = Project(user_id=other.id, name="Other", base_url="https://other.example",
                 default_language="ar", country="EG")
    db.add(p2)
    db.commit()
    other_pid = p2.id
    db.close()
    r = client.get(f"/projects/{other_pid}/export/issues/schema_generic_only.csv",
                   follow_redirects=False)
    assert r.status_code == 303

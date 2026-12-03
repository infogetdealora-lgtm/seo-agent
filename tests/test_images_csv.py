"""CSV export: pages with images missing alt text (prioritisation list)."""
import os

os.environ["DATABASE_URL"] = "sqlite:////tmp/images_csv.db"

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402


@pytest.fixture()
def client():
    from app.main import app
    from app.db.session import Base, engine, SessionLocal
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    from app.db.models import Project, User, CrawlRun, Page
    from app.web.auth import hash_password

    db = SessionLocal()
    db.add(User(email="csv@example.com", password_hash=hash_password("Secret123!"),
                is_admin=True, email_confirmed=True))
    db.commit()
    user = db.query(User).filter_by(email="csv@example.com").first()
    p = Project(user_id=user.id, name="CSV", base_url="https://example.com",
                default_language="ar", country="EG")
    db.add(p)
    db.commit()
    run = CrawlRun(project_id=p.id, status="done")
    db.add(run)
    db.commit()
    db.add_all([
        Page(crawl_run_id=run.id, url="https://example.com/a", status_code=200,
             images_without_alt=5),
        Page(crawl_run_id=run.id, url="https://example.com/b", status_code=200,
             images_without_alt=2),
        Page(crawl_run_id=run.id, url="https://example.com/c", status_code=200,
             images_without_alt=0),
    ])
    db.commit()
    pid = p.id
    db.close()

    c = TestClient(app)
    r = c.post("/login", data={"email": "csv@example.com", "password": "Secret123!"},
               follow_redirects=False)
    assert r.status_code == 303
    c.pid = pid
    return c


def test_images_csv(client):
    r = client.get(f"/projects/{client.pid}/export/images.csv")
    assert r.status_code == 200
    assert "text/csv" in r.headers["content-type"]
    assert "attachment" in r.headers["content-disposition"]
    body = r.text.lstrip("\ufeff")
    lines = [ln for ln in body.splitlines() if ln.strip()]
    assert lines[0] == "page_url,images_without_alt"
    assert lines[1] == "https://example.com/a,5"
    assert lines[2] == "https://example.com/b,2"
    assert len(lines) == 3  # the page with no missing alt is left out


def test_images_csv_needs_ownership(client):
    from app.db.session import SessionLocal
    from app.db.models import Project, User
    from app.web.auth import hash_password
    db = SessionLocal()
    db.add(User(email="other@example.com", password_hash=hash_password("Secret123!"),
                email_confirmed=True))
    db.commit()
    other = db.query(User).filter_by(email="other@example.com").first()
    p2 = Project(user_id=other.id, name="Other", base_url="https://other.example",
                 default_language="ar", country="EG")
    db.add(p2)
    db.commit()
    other_pid = p2.id
    db.close()
    r = client.get(f"/projects/{other_pid}/export/images.csv", follow_redirects=False)
    assert r.status_code == 303

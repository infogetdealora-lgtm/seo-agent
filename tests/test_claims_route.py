"""The claims review list endpoint: collected, grouped, never judged."""
import os

os.environ.setdefault("DATABASE_URL", "sqlite:////tmp/claims_route_test.db")
os.environ.setdefault("SECRET_KEY", "test-secret-key")
from fastapi.testclient import TestClient  # noqa: E402

from app.main import app  # noqa: E402

client = TestClient(app)


def _setup(email, *, with_crawl=True, pages=()):
    from app.db.models import CrawlRun, Page, Project
    from app.db.session import SessionLocal
    from app.web import auth

    db = SessionLocal()
    user = db.query(auth.User).filter_by(email=email).first()
    if not user:
        user = auth.create_user(db, email, "Passw0rd-clm", confirmed=True)
    proj = Project(user_id=user.id, name="clm", base_url="https://clm.test")
    db.add(proj)
    db.commit()
    db.refresh(proj)
    pid = proj.id
    if with_crawl:
        run = CrawlRun(project_id=pid, status="done")
        db.add(run)
        db.commit()
        db.refresh(run)
        for url, extras in pages:
            db.add(Page(crawl_run_id=run.id, url=url, status_code=200,
                        word_count=500, extras=extras))
        db.commit()
    db.close()
    return email, pid


def test_claims_are_grouped_by_page_and_never_judged():
    email, pid = _setup("clm-a@zuhoor.dev", pages=[
        ("https://clm.test/p1", {"claims": [{"type": "stat",
                                             "text": "98% من العملاء راضين."}]}),
        ("https://clm.test/p2", {}),
    ])
    client.post("/login", data={"email": email, "password": "Passw0rd-clm"})
    body = client.get(f"/projects/{pid}/claims.json").json()
    assert len(body["claims"]) == 1
    assert body["claims"][0]["type"] == "stat"
    assert body["pages_measured"] == 1
    assert body["pages_unmeasured"] == 1
    # no verdict anywhere in the payload
    assert "verdict" not in body and "false" not in body


def test_no_crawl_is_404():
    email, pid = _setup("clm-b@zuhoor.dev", with_crawl=False)
    client.post("/login", data={"email": email, "password": "Passw0rd-clm"})
    r = client.get(f"/projects/{pid}/claims.json")
    assert r.status_code == 404

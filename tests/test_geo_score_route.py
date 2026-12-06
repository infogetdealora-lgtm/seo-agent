"""The unified GEO score endpoint: it reads the crawl's own evidence."""
import os

os.environ.setdefault("DATABASE_URL", "sqlite:////tmp/geo_score_test.db")
os.environ.setdefault("SECRET_KEY", "test-secret-key")
from fastapi.testclient import TestClient  # noqa: E402

from app.main import app  # noqa: E402

client = TestClient(app)


def _setup(email="geo-a@zuhoor.dev", *, with_crawl=True, issues=()):
    from app.db.models import CrawlRun, Issue, Project
    from app.db.session import SessionLocal
    from app.web import auth

    db = SessionLocal()
    user = db.query(auth.User).filter_by(email=email).first()
    if not user:
        user = auth.create_user(db, email, "Passw0rd-geo", confirmed=True)
    proj = Project(user_id=user.id, name="geo", base_url="https://geo.test")
    db.add(proj)
    db.commit()
    db.refresh(proj)
    pid = proj.id
    if with_crawl:
        run = CrawlRun(project_id=pid, status="done")
        db.add(run)
        db.commit()
        db.refresh(run)
        for cid in issues:
            db.add(Issue(crawl_run_id=run.id, check_id=cid, severity="medium",
                         details={}))
        db.commit()
    db.close()
    return email, pid


def test_score_endpoint_returns_a_score_over_measured_pillars():
    email, pid = _setup(issues=("cit_no_direct_answer",))
    client.post("/login", data={"email": email, "password": "Passw0rd-geo"})
    r = client.get(f"/projects/{pid}/geo-score.json")
    assert r.status_code == 200
    body = r.json()
    assert body["score"] is not None
    assert body["coverage"] > 0
    pillar = next(p for p in body["pillars"] if p["id"] == "answer_first")
    assert pillar["failed"] == ["cit_no_direct_answer"]


def test_visual_pillars_read_not_measured_when_the_crawl_has_no_visual_evidence():
    email, pid = _setup("geo-b@zuhoor.dev")
    client.post("/login", data={"email": email, "password": "Passw0rd-geo"})
    body = client.get(f"/projects/{pid}/geo-score.json").json()
    acc = next(p for p in body["pillars"] if p["id"] == "accessibility")
    assert acc["measured"] is False and acc["score"] is None


def test_no_crawl_is_a_404_not_a_zero_score():
    email, pid = _setup("geo-c@zuhoor.dev", with_crawl=False)
    client.post("/login", data={"email": email, "password": "Passw0rd-geo"})
    r = client.get(f"/projects/{pid}/geo-score.json")
    assert r.status_code == 404
    assert r.json()["error"] == "no_crawl"

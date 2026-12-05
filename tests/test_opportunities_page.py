"""Opportunities page: renders every detected opportunity with its evidence,
refreshes the detectors, and never shows a task without numbers behind it."""
import os

os.environ.setdefault("DATABASE_URL", "sqlite:////tmp/opps_page_test.db")
os.environ.setdefault("SECRET_KEY", "test-secret-key")
from fastapi.testclient import TestClient  # noqa: E402

from app.main import app  # noqa: E402

client = TestClient(app)


def _setup(email="opps-a@zuhoor.dev"):
    from app.db.models import Opportunity, Project
    from app.db.session import SessionLocal
    from app.web import auth

    db = SessionLocal()
    user = db.query(auth.User).filter_by(email=email).first()
    if not user:
        user = auth.create_user(db, email, "Passw0rd-opps", confirmed=True)
    proj = Project(user_id=user.id, name="opps", base_url="https://opps.test")
    db.add(proj)
    db.commit()
    db.refresh(proj)
    db.query(Opportunity).filter_by(project_id=proj.id).delete()
    db.add(Opportunity(project_id=proj.id, type="near_page_one",
                       target="تأشيرة تركيا", score=42.0,
                       evidence={"query": "تأشيرة تركيا", "avg_position": 13.2,
                                 "impressions": 410, "clicks": 6,
                                 "pages": ["https://opps.test/a"]},
                       status="open"))
    db.add(Opportunity(project_id=proj.id, type="low_ctr",
                       target="https://opps.test/b", score=31.0,
                       evidence={"page": "https://opps.test/b",
                                 "query": "فيزا شنغن", "avg_position": 4.1,
                                 "impressions": 900, "ctr": 0.008,
                                 "expected_ctr": 0.055,
                                 "missed_clicks_estimate": 42},
                       status="open"))
    db.commit()
    pid = proj.id
    db.close()
    return email, pid


def test_opportunities_page_lists_evidence():
    email, pid = _setup()
    client.post("/login", data={"email": email, "password": "Passw0rd-opps"})
    r = client.get(f"/projects/{pid}/opportunities")
    assert r.status_code == 200
    body = r.text
    # both opportunities and their numbers are on the page
    assert "تأشيرة تركيا" in body
    assert "410" in body          # impressions
    assert "13.2" in body         # average position
    assert "42" in body           # missed-clicks estimate / score
    # grouped headings for the two detected types
    assert "قريبة من الصفحة الأولى" in body
    assert "ظهور عالي وضغط قليل" in body


def test_opportunities_page_english():
    email, pid = _setup("opps-b@zuhoor.dev")
    client.post("/login", data={"email": email, "password": "Passw0rd-opps"})
    client.get("/lang/en")
    r = client.get(f"/projects/{pid}/opportunities")
    assert r.status_code == 200
    assert "Opportunities" in r.text
    assert "Close to page one" in r.text
    client.get("/lang/ar")


def test_opportunities_empty_state():
    email, pid = _setup("opps-c@zuhoor.dev")
    from app.db.models import Opportunity
    from app.db.session import SessionLocal
    db = SessionLocal()
    db.query(Opportunity).filter_by(project_id=pid).delete()
    db.commit()
    db.close()
    client.post("/login", data={"email": email, "password": "Passw0rd-opps"})
    r = client.get(f"/projects/{pid}/opportunities")
    assert r.status_code == 200
    assert "لا توجد فرص مكتشفة" in r.text


def test_refresh_rebuilds_opportunities_and_plan():
    email, pid = _setup("opps-d@zuhoor.dev")
    from app.db.models import Opportunity, Task
    from app.db.session import SessionLocal
    from app.core.planner.weekly import iso_week
    db = SessionLocal()
    db.query(Opportunity).filter_by(project_id=pid).delete()
    db.query(Task).filter_by(project_id=pid).delete()
    db.commit()
    db.close()
    client.post("/login", data={"email": email, "password": "Passw0rd-opps"})
    r = client.post(f"/projects/{pid}/opportunities/refresh", follow_redirects=False)
    assert r.status_code == 303
    assert "notice=refreshed" in r.headers["location"]
    # no GSC rows for this project, so nothing is invented
    db = SessionLocal()
    assert db.query(Opportunity).filter_by(project_id=pid).count() == 0
    assert db.query(Task).filter_by(project_id=pid, week=iso_week()).count() == 0
    db.close()


def test_opportunities_page_requires_login():
    email, pid = _setup("opps-e@zuhoor.dev")
    client.cookies.clear()
    r = client.get(f"/projects/{pid}/opportunities", follow_redirects=False)
    assert r.status_code == 303
    assert r.headers["location"].startswith("/login")


def test_opportunity_links_to_a_prefilled_proposal():
    email, pid = _setup("opps-f@zuhoor.dev")
    client.post("/login", data={"email": email, "password": "Passw0rd-opps"})
    r = client.get(f"/projects/{pid}/opportunities")
    assert "حوّلها لتغيير مقترح" in r.text
    assert f"/projects/{pid}/changes?entity_type=page" in r.text
    # the low-ctr opportunity maps to the title field
    assert "field=title" in r.text


def test_propose_route_records_the_change():
    email, pid = _setup("opps-g@zuhoor.dev")
    from app.db.models import Change
    from app.db.session import SessionLocal
    client.post("/login", data={"email": email, "password": "Passw0rd-opps"})
    r = client.post(f"/projects/{pid}/changes/propose",
                    data={"entity_type": "page", "entity_id": "https://opps.test/b",
                          "field": "title", "before": "قديم", "after": "جديد",
                          "reason_ar": "CTR ضعيف"},
                    follow_redirects=False)
    assert r.status_code == 303
    assert "notice=proposed" in r.headers["location"]
    db = SessionLocal()
    row = db.query(Change).filter_by(project_id=pid, field="title").first()
    assert row and row.after == "جديد" and row.status == "proposed"
    db.close()

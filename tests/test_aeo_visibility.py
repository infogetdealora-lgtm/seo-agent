"""Item F: the AI-visibility numbers on the existing AEO screen.

Every number must carry its denominator, and a project with no measurement must
read "not measured" - never zero (parent rule, 2026-12-06). No network, no model:
the rows are written straight into the aeo_* tables.
"""
import os

os.environ.setdefault("DATABASE_URL", "sqlite:////tmp/aeo_visibility_test.db")
os.environ.setdefault("SECRET_KEY", "test-secret-key")
from fastapi.testclient import TestClient  # noqa: E402

from app.main import app  # noqa: E402

client = TestClient(app)


def _setup(email, rows):
    """One project; `rows` is a list of (mentioned, cited, recommended, position)."""
    from app.db.models import AeoAnswer, AeoQuestion, AeoScore, Project
    from app.db.session import SessionLocal
    from app.web import auth

    db = SessionLocal()
    user = db.query(auth.User).filter_by(email=email).first()
    if not user:
        user = auth.create_user(db, email, "Passw0rd-vis", confirmed=True)
    proj = Project(user_id=user.id, name="Zuhoor", base_url="https://vis.test")
    db.add(proj)
    db.commit()
    db.refresh(proj)
    pid = proj.id
    for i, (mentioned, cited, recommended, position) in enumerate(rows):
        q = AeoQuestion(project_id=pid, qid=f"q{i}", text=f"أفضل متجر {i}؟")
        db.add(q)
        db.commit()
        db.refresh(q)
        a = AeoAnswer(project_id=pid, run_id="r1", question_id=q.id, sample=0,
                      provider="fake", model="fake-1", text="answer text")
        db.add(a)
        db.commit()
        db.refresh(a)
        db.add(AeoScore(project_id=pid, run_id="r1", answer_id=a.id,
                        mentioned=mentioned, cited=cited, recommended=recommended,
                        position=position, evidence="ننصح بـ Zuhoor" if recommended else "",
                        competitors=["Other"], nobody=not mentioned and not recommended))
    db.commit()
    db.close()
    return email, pid


def test_numbers_carry_their_denominator():
    email, pid = _setup("vis-a@zuhoor.dev", [
        (True, True, True, 1),
        (True, False, False, 2),
        (False, False, False, None),
        (False, False, False, None),
    ])
    client.post("/login", data={"email": email, "password": "Passw0rd-vis"})
    body = client.get(f"/projects/{pid}/visibility.json").json()
    assert body["answers"] == 4
    assert body["mention_rate"] == 50.0
    assert body["citation_rate"] == 25.0
    assert body["recommendation_rate"] == 25.0
    assert body["avg_position"] == 1.5
    # 2 of our mentions vs 4 competitor mentions across the 4 answers
    assert body["share_of_voice"] == round(2 / (2 + 4) * 100, 1)
    assert len(body["fixes"]) == 3
    assert [f["kind"] for f in body["fixes"]] == [
        "not_cited", "not_mentioned", "not_mentioned"]


def test_no_measurement_is_not_measured_not_zero():
    email, pid = _setup("vis-b@zuhoor.dev", [])
    client.post("/login", data={"email": email, "password": "Passw0rd-vis"})
    r = client.get(f"/projects/{pid}/visibility.json")
    assert r.status_code == 404
    assert r.json()["error"] == "not_measured"


def test_page_shows_the_section_in_both_languages():
    email, pid = _setup("vis-c@zuhoor.dev", [(True, True, True, 1), (False, False, False, None)])
    client.post("/login", data={"email": email, "password": "Passw0rd-vis"})
    ar = client.get(f"/projects/{pid}/aeo").text
    assert "ظهورك في إجابات الذكاء الاصطناعي" in ar
    assert "من 2 إجابة" in ar
    assert "50.0%" in ar
    client.get("/lang/en")
    en = client.get(f"/projects/{pid}/aeo").text
    assert "Your presence in AI answers" in en
    assert "of 2 answers" in en
    client.get("/lang/ar")


def test_page_without_data_says_unmeasured():
    email, pid = _setup("vis-d@zuhoor.dev", [])
    client.post("/login", data={"email": email, "password": "Passw0rd-vis"})
    html = client.get(f"/projects/{pid}/aeo").text
    assert "غير مقاس" in html

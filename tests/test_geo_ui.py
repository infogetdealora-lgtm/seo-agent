"""The GEO card shows «غير مقاسة» where there is no measurement, not a zero.

The score itself already refused to turn a missing pillar into a zero (R139),
but the number only existed as JSON. The dashboard now draws it, and an
unmeasured pillar prints words in the slot where a measured one prints its
number - so missing evidence cannot read as a bad grade or a clean pass
(parent, 2026-12-06).
"""
import os

os.environ.setdefault("DATABASE_URL", "sqlite:////tmp/geo_ui_test.db")
os.environ.setdefault("SECRET_KEY", "test-secret-key")

from fastapi.testclient import TestClient  # noqa: E402

from app.main import app  # noqa: E402

client = TestClient(app)


def _project(email="geo-ui@zuhoor.dev", *, with_crawl=True, issues=()):
    from app.db.models import CrawlRun, Issue, Project
    from app.db.session import SessionLocal
    from app.web import auth

    db = SessionLocal()
    user = db.query(auth.User).filter_by(email=email).first()
    if not user:
        user = auth.create_user(db, email, "Passw0rd-geo-ui", confirmed=True)
    proj = Project(user_id=user.id, name="geo-ui", base_url="https://geo-ui.test")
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
            db.add(Issue(crawl_run_id=run.id, check_id=cid, severity="medium", details={}))
        db.commit()
    db.close()
    return db_email(email), pid


def db_email(email):
    return email


def _ui(pid, lang="ar"):
    from app.db.session import SessionLocal
    from app.web.routes_aeo import geo_for_ui

    db = SessionLocal()
    try:
        return geo_for_ui(db, pid, lang)
    finally:
        db.close()


def test_a_pillar_with_no_check_is_labelled_not_measured_in_arabic():
    _, pid = _project(issues=("cit_no_direct_answer",))
    got = _ui(pid, "ar")
    assert got["available"] is True
    unmeasured = [p for p in got["pillars"] if not p["measured"]]
    assert unmeasured, "the visual pillar has no evidence in this crawl"
    for p in unmeasured:
        assert p["score"] is None and p["band"] is None
    titles = [p["title"] for p in got["pillars"]]
    assert "الوصولية" in titles
    assert got["unmeasured_count"] == len(unmeasured)


def test_the_same_card_speaks_english_on_the_english_page():
    _, pid = _project(email="geo-ui-en@zuhoor.dev")
    got = _ui(pid, "en")
    titles = [p["title"] for p in got["pillars"]]
    assert "Accessibility" in titles
    assert all(p["title"] != p["id"] for p in got["pillars"]), "every title is translated"


def test_the_gaps_are_named_in_the_page_language():
    _, pid = _project(email="geo-ui-gap@zuhoor.dev")
    ar = _ui(pid, "ar")["gaps"]
    en = _ui(pid, "en")["gaps"]
    assert len(ar) == len(en) >= 5
    assert any("citation" in g.lower() for g in en)
    assert any("الاستشهاد" in g for g in ar)


def test_no_finished_crawl_is_said_in_words_not_a_zero():
    _, pid = _project(email="geo-ui-none@zuhoor.dev", with_crawl=False)
    got = _ui(pid, "ar")
    assert got["available"] is False
    assert "غير متاحة" in got["note"] and "صفر" in got["note"]


def test_the_dashboard_draws_the_card_with_the_words_not_measured():
    email, pid = _project(email="geo-ui-page@zuhoor.dev", issues=("cit_no_direct_answer",))
    client.post("/login", data={"email": email, "password": "Passw0rd-geo-ui"})
    r = client.get(f"/projects/{pid}/dashboard")
    assert r.status_code == 200
    body = r.text
    assert "geo-pillars" in body
    assert "غير مقاسة" in body
    assert "الوصولية" in body

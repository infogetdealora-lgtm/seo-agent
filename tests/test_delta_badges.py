"""Items 43 / 59: every figure carries a coloured direction badge.

Green = improved, red = worse, orange = flat or nothing to compare with, and
each badge carries an arrow and the change text so colour is never the only
signal. The landing demo shows the three states; the dashboard computes them
from stored Search Console rows against the 28 days before the current window.
"""
import datetime as dt
import os

os.environ.setdefault("DATABASE_URL", "sqlite:////tmp/delta_badges_test.db")
os.environ.setdefault("SECRET_KEY", "test-secret-key")

from fastapi.testclient import TestClient  # noqa: E402

from app.core.planner.dashboard import delta_of  # noqa: E402
from app.main import app  # noqa: E402

client = TestClient(app)


def test_delta_of_reads_direction_and_change():
    assert delta_of(120, 100) == {"dir": "up", "pct": 20}
    assert delta_of(80, 100) == {"dir": "down", "pct": -20}
    assert delta_of(100, 100)["dir"] == "flat"
    assert delta_of(100, 100)["pct"] == 0
    # smaller is better: average position dropping from 18 to 12 is a gain
    assert delta_of(12, 18, invert=True)["dir"] == "up"
    # nothing to compare against is a warning, not a silent zero
    assert delta_of(7, 0) == {"dir": "warn", "pct": None}
    assert delta_of(0, None) == {"dir": "warn", "pct": None}
    assert delta_of(0, 0)["dir"] == "flat"


def _project(email="delta@zuhoor.dev"):
    from app.db.models import Connection, GscQuery, Project
    from app.db.session import SessionLocal
    from app.web import auth

    db = SessionLocal()
    user = db.query(auth.User).filter_by(email=email).first()
    if not user:
        user = auth.create_user(db, email, "Passw0rd-delta", confirmed=True)
    proj = Project(user_id=user.id, name="delta", base_url="https://delta.test")
    db.add(proj)
    db.commit()
    db.refresh(proj)
    pid = proj.id
    # the health card sits in the "connected" branch of the page, so the
    # project needs an active Search Console connection for it to draw
    db.add(Connection(project_id=pid, type="gsc", status="active"))
    db.commit()
    today = dt.date.today()
    # current window: the query is in the top 10, so visibility is 100
    for d in range(0, 28):
        clicks = 5 if 7 <= d < 14 else 1
        day = today - dt.timedelta(days=d)
        db.add(GscQuery(project_id=pid, date=dt.datetime(day.year, day.month, day.day),
                        query="rising query", page="https://delta.test/a", clicks=clicks,
                        impressions=100, ctr=clicks / 100, position=5.0))
    # the 28 days before: outside the top 10, and more clicks a week than now
    for d in range(28, 56):
        day = today - dt.timedelta(days=d)
        db.add(GscQuery(project_id=pid, date=dt.datetime(day.year, day.month, day.day),
                        query="rising query", page="https://delta.test/a", clicks=5,
                        impressions=100, ctr=.05, position=20.0))
    db.commit()
    db.close()
    return email, pid


def test_the_dashboard_prints_a_green_and_a_red_badge():
    email, pid = _project()
    client.post("/login", data={"email": email, "password": "Passw0rd-delta"})
    r = client.get(f"/projects/{pid}/dashboard")
    assert r.status_code == 200
    body = r.text
    assert "delta delta-up" in body, "visibility rose, so the badge is green"
    assert "delta delta-down" in body, "clicks fell week over week, so it is red"
    assert "▲" in body and "▼" in body
    assert "%" in body, "the badge carries the change text"


def test_the_landing_shows_the_three_colour_states():
    r = client.get("/landing")
    assert r.status_code == 200
    body = r.text
    for cls in ("zsd-up", "zsd-down"):
        assert cls in body, f"the KPI row is missing the {cls} state"
    assert 'class="warn"' in body, "the keyword chips carry the orange steady state"
    assert "▲" in body and "▼" in body and "■" in body


def _crawl(pid, issues, pages=20):
    from app.db.models import CrawlRun, Issue
    from app.db.session import SessionLocal

    db = SessionLocal()
    run = CrawlRun(project_id=pid, status="done", pages_count=pages)
    db.add(run)
    db.commit()
    db.refresh(run)
    for sev in issues:
        db.add(Issue(crawl_run_id=run.id, check_id="cit_no_direct_answer", severity=sev, details={}))
    db.commit()
    db.close()


def test_the_technical_score_gets_a_badge_only_against_a_real_earlier_crawl():
    email, pid = _project(email="tech-delta@zuhoor.dev")
    client.post("/login", data={"email": email, "password": "Passw0rd-delta"})
    _crawl(pid, ["critical"] * 30)
    body = client.get(f"/projects/{pid}/dashboard").text
    assert "card health tech" in body
    assert "delta delta-" not in body.split("card health tech")[1][:400], \
        "one crawl is nothing to compare against, so no badge is drawn"

    _crawl(pid, [])
    body = client.get(f"/projects/{pid}/dashboard").text
    card = body.split("card health tech")[1][:400]
    assert "delta delta-up" in card, "the score rose against the earlier crawl"
    assert "▲" in card

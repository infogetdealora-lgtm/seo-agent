"""The project screen's «last crawl» line must show when the scan FINISHED.

Regression: the card printed `run.started_at`, so a scan that finished today
read as the day it started (run 56: started 2026-12-08 03:21 UTC, finished
2026-12-10 09:48 UTC, and the screen said 8 December). The finish time is the
line; the start time is its own field under it.
"""
import datetime as dt
import os

os.environ["DATABASE_URL"] = "sqlite:////tmp/proj_last_scan_time.db"

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

STARTED = dt.datetime(2026, 12, 8, 3, 21, 29)
FINISHED = dt.datetime(2026, 12, 10, 9, 48, 5)


@pytest.fixture()
def client():
    from app.main import app
    from app.db.session import Base, engine, SessionLocal
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    from app.db.models import CrawlRun, Project, User
    from app.web.auth import hash_password

    db = SessionLocal()
    db.add(User(email="lastscan@example.com",
                password_hash=hash_password("Secret123!"),
                is_admin=True, email_confirmed=True))
    db.commit()
    user = db.query(User).filter_by(email="lastscan@example.com").first()
    p = Project(user_id=user.id, name="LastScan", base_url="https://example.com",
                default_language="ar", country="KW")
    db.add(p)
    db.commit()
    db.add(CrawlRun(project_id=p.id, status="done", started_at=STARTED,
                    last_activity_at=FINISHED, finished_at=FINISHED,
                    pages_count=40))
    db.commit()
    pid = p.id
    db.close()

    c = TestClient(app)
    c.post("/login", data={"email": "lastscan@example.com",
                           "password": "Secret123!"}, follow_redirects=False)
    c.pid = pid
    return c


def _card(html: str) -> str:
    """The «last crawl» card only - the start date may legitimately appear
    elsewhere on the page (other panels, exports)."""
    i = max(html.find("آخر فحص"), html.find("Last crawl"))
    assert i != -1, "the last-crawl card is missing from the project page"
    return html[i:i + 2500]


def test_last_crawl_line_shows_the_finish_time(client):
    r = client.get(f"/projects/{client.pid}")
    assert r.status_code == 200
    assert "password" not in r.text[:400].lower(), "login page: " + r.text[:300]
    card = _card(r.text)
    marks = [m for m in (card.find("بدأ في"), card.find("started")) if m != -1]
    assert marks, card[:600]
    finish_line = card[:min(marks)]
    # 2026-12-10 09:48 UTC = 11:48 Cairo; the old bug printed 05:21 Cairo.
    assert "11:48" in finish_line, finish_line
    assert "05:21" not in finish_line, "the finish line still shows the start time"


def test_start_time_kept_as_its_own_field(client):
    r = client.get(f"/projects/{client.pid}")
    card = _card(r.text)
    marks = [m for m in (card.find("بدأ في"), card.find("started")) if m != -1]
    assert marks, card[:600]
    assert "05:21" in card[min(marks):], card[:600]


def test_english_locale_shows_the_same_finish_time(client):
    client.get("/lang/en")
    r = client.get(f"/projects/{client.pid}")
    card = _card(r.text)
    marks = [m for m in (card.find("started"), card.find("بدأ في")) if m != -1]
    assert marks, card[:600]
    assert "11:48" in card[:min(marks)]
    assert "05:21" not in card[:min(marks)]



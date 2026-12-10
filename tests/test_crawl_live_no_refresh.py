"""The scan screen updates itself, without a reload (Ahmed, 2026-12-10).

Measured on live project 21: while the run was queued -> claimed -> running,
the page had no #cl-fill, no #cl-list and no #cl-bar in the DOM at all, and the
status poll answered pct 40 with 110/110 checks done (the previous attempt's
blob). So the bar never moved, the steps were missing, and the only way to see
progress was a manual refresh - the complaint that started this work.
"""
import datetime as dt
import json
import os

os.environ["DATABASE_URL"] = "sqlite:////tmp/crawl_live_no_refresh.db"

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

STARTED = dt.datetime(2026, 12, 10, 9, 0, 0)
STALE_BLOB = json.dumps({
    "stage": "done",
    "checks": [{"id": "c1", "ar": "فحص", "en": "check", "state": "done", "n": 0},
               {"id": "c2", "ar": "فحص تاني", "en": "check 2", "state": "done", "n": 0}],
    "checks_total": 2, "checks_done": 2,
})


@pytest.fixture()
def client():
    from app.main import app
    from app.db.session import Base, engine, SessionLocal
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    from app.db.models import CrawlRun, Project, User
    from app.web.auth import hash_password

    db = SessionLocal()
    db.add(User(email="live@example.com", password_hash=hash_password("Secret123!"),
                is_admin=True, email_confirmed=True))
    db.commit()
    user = db.query(User).filter_by(email="live@example.com").first()
    p = Project(user_id=user.id, name="Live", base_url="https://example.com",
                default_language="ar", country="KW")
    db.add(p)
    db.commit()
    db.add(CrawlRun(project_id=p.id, status="running", started_at=STARTED,
                    pages_count=40, queue_cap=40, live_checks=STALE_BLOB))
    db.commit()
    pid = p.id
    db.close()

    c = TestClient(app)
    c.post("/login", data={"email": "live@example.com", "password": "Secret123!"},
           follow_redirects=False)
    c.pid = pid
    return c


def test_page_renders_the_live_block_for_a_queued_run(client):
    """A scan started from the page comes back queued, not running: the block
    has to be in the DOM from that moment or nothing can update it."""
    from app.db.session import SessionLocal
    from app.db.models import CrawlRun
    db = SessionLocal()
    run = db.query(CrawlRun).first()
    run.status = "queued"
    db.commit()
    db.close()

    r = client.get(f"/projects/{client.pid}")
    assert r.status_code == 200
    assert 'id="crawl-live"' in r.text
    assert 'id="cl-fill"' in r.text
    assert 'id="cl-list"' in r.text


def test_status_ignores_the_previous_attempts_checklist(client):
    r = client.get(f"/projects/{client.pid}/status")
    assert r.status_code == 200
    st = r.json()
    assert st["status"] in ("running", "claimed"), st
    assert st["pct"] < 100, st
    # the stale blob said 2/2 done; this run has not finished a check yet, so
    # every check it draws is pending and nothing reads as already done
    states = {c["state"] for c in (st.get("checks") or [])}
    assert states <= {"pending"}, states
    assert st.get("checks_done") in (None, 0), st


def _fresh(client):
    """The poll answers from a 2s cache keyed by project+account; a test that
    changes the row must not read the previous answer."""
    from app.web import routes as _r
    _r._STATUS_CACHE.clear()
    return client


def test_queued_run_says_it_is_waiting_and_carries_the_error_text_field(client):
    from app.db.session import SessionLocal
    from app.db.models import CrawlRun
    db = SessionLocal()
    run = db.query(CrawlRun).first()
    run.status = "queued"
    db.commit()
    db.close()
    st = _fresh(client).get(f"/projects/{client.pid}/status").json()
    assert st["phase"] == "queued"
    assert st["phase_text"]
    assert "error_text" in st


def test_stopped_run_carries_a_readable_reason(client):
    from app.db.session import SessionLocal
    from app.db.models import CrawlRun
    db = SessionLocal()
    run = db.query(CrawlRun).first()
    run.status = "failed"
    run.error = "__time_budget__"
    db.commit()
    db.close()
    st = _fresh(client).get(f"/projects/{client.pid}/status").json()
    assert st["status"] == "failed"
    assert st["error_text"] and "__time_budget__" not in st["error_text"]


def test_the_poller_never_reloads_the_page():
    src = open("app/web/static/crawl-live.js").read()
    body = src.split("*/", 1)[1]   # ignore the header comment
    assert "location.reload" not in body
    assert "2500" in body, "poll cadence must stay 2.5s"
    assert "setInterval" not in body


def test_every_row_moves_even_when_the_server_drew_no_count_cell():
    """Run 71 on live: the first row had no .cl-n, the poller threw there, and
    111 of 112 rows stayed on the hourglass while the bar read 85%. The header
    card also kept saying «claimed» above a finished bar."""
    import shutil
    import subprocess
    if not shutil.which("node"):
        pytest.skip("node not installed")
    out = subprocess.run(["node", "tests/js/crawl_live_rows.js"], capture_output=True,
                         text=True, timeout=30, cwd=os.path.dirname(os.path.dirname(__file__)) or ".")
    assert out.returncode == 0, out.stderr
    r = json.loads(out.stdout.strip().splitlines()[-1])
    assert r["s1"] == ["cl-item done", "cl-item done", "cl-item running", "cl-item pending"]
    assert r["s2"] == ["cl-item done"] * 4
    assert r["state"] == "done" and r["st"] == "DONE" and str(r["pages"]) == "6"


def test_a_claimed_run_never_prints_a_raw_translation_key(client):
    from app.db.session import SessionLocal
    from app.db.models import CrawlRun
    db = SessionLocal()
    db.query(CrawlRun).filter_by(project_id=client.pid).update({"status": "claimed"})
    db.commit(); db.close()
    html = client.get(f"/projects/{client.pid}").text
    assert "project.status.claimed" not in html
    assert 'id="cl-last-st"' in html and 'id="cl-last-ic"' in html

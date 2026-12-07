"""Bing AI Performance import (research plan 2.2).

Microsoft publishes no API for the AI Performance report, so the app imports
the report's own export. The export's headers are undocumented, so the screen
must refuse a file it does not recognise and print the columns it saw, rather
than guess a mapping or store zeros.
"""
import datetime as dt
import os

os.environ.setdefault("DATABASE_URL", "sqlite:////tmp/bing_ai.db")
os.environ.setdefault("ENCRYPTION_KEY", "3rZ8kM0aWQ2yTn5vBc1xLp7dHs4jFg6uKe9oRi2tYq8=")
from fastapi.testclient import TestClient  # noqa: E402

from app.main import app  # noqa: E402
from app.web import auth  # noqa: E402

client = TestClient(app)

GOOD = (
    "Date,Total Citations,Average Cited Pages,Grounding Query\n"
    "2026-12-01,120,14,cheapest flight to cairo\n"
    "2026-12-01,40,6,coupon code\n"
    "2026-12-02,75,9,coupon code\n"
)


def _setup(email):
    from app.db.models import Project
    from app.db.session import SessionLocal

    db = SessionLocal()
    u = db.query(auth.User).filter_by(email=email).first()
    if not u:
        u = auth.create_user(db, email, "Passw0rd-bai", confirmed=True)
    p = Project(user_id=u.id, name="bai", base_url="https://bai.test",
                default_language="ar", country="EG")
    db.add(p)
    db.commit()
    db.refresh(p)
    pid = p.id
    db.close()
    client.post("/login", data={"email": email, "password": "Passw0rd-bai"})
    return pid


def _upload(pid, body, name="ai.csv"):
    return client.post(f"/projects/{pid}/bing-ai/import",
                       files={"file": (name, body.encode("utf-8"), "text/csv")},
                       follow_redirects=False)


def test_a_real_export_is_stored_with_its_queries_and_counts():
    from app.db.models import BingAiDaily
    from app.db.session import SessionLocal

    pid = _setup("bai1@zuhoor.dev")
    r = _upload(pid, GOOD)
    assert r.status_code == 303
    assert "bai=3" in r.headers["location"]
    db = SessionLocal()
    rows = db.query(BingAiDaily).filter_by(project_id=pid).all()
    assert len(rows) == 3
    assert {x.query for x in rows} == {"cheapest flight to cairo", "coupon code"}
    assert sum(x.citations for x in rows) == 235
    assert all(x.date == dt.datetime(2026, 12, 1) or x.date == dt.datetime(2026, 12, 2)
               for x in rows)
    db.close()
    html = client.get(f"/projects/{pid}/bing-ai").text
    assert "235" in html and "cheapest flight to cairo" in html


def test_reimporting_a_date_replaces_it_instead_of_duplicating():
    from app.db.models import BingAiDaily
    from app.db.session import SessionLocal

    pid = _setup("bai2@zuhoor.dev")
    _upload(pid, GOOD)
    _upload(pid, GOOD)
    db = SessionLocal()
    assert db.query(BingAiDaily).filter_by(project_id=pid).count() == 3
    db.close()


def test_a_file_it_cannot_read_is_refused_and_its_columns_are_printed():
    from app.db.models import BingAiDaily
    from app.db.session import SessionLocal

    pid = _setup("bai3@zuhoor.dev")
    r = _upload(pid, "Foo,Bar,Baz\n1,2,3\n")
    assert r.status_code == 303
    assert "bai=headers" in r.headers["location"]
    db = SessionLocal()
    assert db.query(BingAiDaily).filter_by(project_id=pid).count() == 0
    db.close()
    html = client.get(f"/projects/{pid}/bing-ai?bai=headers").text
    # The page names the columns it saw, so the next upload can be matched.
    assert "Foo" in html and "Bar" in html
    assert "لم يُخزَّن" in html


def test_arabic_headers_are_understood():
    from app.db.models import BingAiDaily
    from app.db.session import SessionLocal

    pid = _setup("bai4@zuhoor.dev")
    body = ("التاريخ,عدد الاستشهادات,الاستعلام\n"
            "2026-12-03,55,كود خصم\n")
    r = _upload(pid, body)
    assert "bai=1" in r.headers["location"]
    db = SessionLocal()
    row = db.query(BingAiDaily).filter_by(project_id=pid).first()
    assert row and row.citations == 55 and row.query == "كود خصم"
    db.close()


def test_a_file_with_no_data_rows_is_not_stored_as_zeros():
    from app.db.models import BingAiDaily
    from app.db.session import SessionLocal

    pid = _setup("bai5@zuhoor.dev")
    body = "Date,Total Citations,Grounding Query\n2026-12-04,,\n"
    r = _upload(pid, body)
    assert "bai=empty" in r.headers["location"]
    db = SessionLocal()
    assert db.query(BingAiDaily).filter_by(project_id=pid).count() == 0
    db.close()

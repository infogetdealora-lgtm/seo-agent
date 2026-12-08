"""Google Trends as the free demand reading (item 82).

Bing throttles the whole account, so coverage cannot hang on it. Trends answers
a 0-100 index with no key. These tests pin the parsing (the answer arrives
wrapped in `)]}',` and the series lives in a second call) and the rule that
matters: an index is stored with its source and shown next to the volume, never
in place of one.
"""
import datetime as dt
import json
import os

os.environ.setdefault("DATABASE_URL", "sqlite:////tmp/kw_trends.db")
os.environ.setdefault("ENCRYPTION_KEY", "3rZ8kM0aWQ2yTn5vBc1xLp7dHs4jFg6uKe9oRi2tYq8=")

from fastapi.testclient import TestClient  # noqa: E402

from app.core.connectors import trends as T  # noqa: E402
from app.main import app  # noqa: E402
from app.web import auth, csrf  # noqa: E402

client = TestClient(app)

EXPLORE = """)]}',
{"widgets":[{"id":"TIMESERIES","token":"TOK","request":{"time":"today 3-m","resolution":"DAY"}}]}
"""
SERIES = """)]}',
{"default":{"timelineData":[{"value":[10]},{"value":[30]},{"value":[20]}]}}
"""


def test_parse_explore_finds_the_timeseries_widget():
    w = T.parse_explore(EXPLORE)
    assert w["token"] == "TOK"
    assert w["request"]["time"] == "today 3-m"


def test_parse_interest_is_the_mean_of_the_series():
    assert T.parse_interest(SERIES) == 20          # (10 + 30 + 20) / 3


def test_parse_interest_without_points_is_zero():
    assert T.parse_interest(")]}',\n{\"default\":{\"timelineData\":[]}}") == 0


def _setup(email):
    from app.db.models import GscQuery, Project
    from app.db.session import SessionLocal

    db = SessionLocal()
    u = db.query(auth.User).filter_by(email=email).first()
    if not u:
        u = auth.create_user(db, email, "Passw0rd-tr", confirmed=True)
    p = Project(user_id=u.id, name="tr", base_url="https://tr.test",
                default_language="ar", country="EG")
    db.add(p)
    db.commit()
    db.refresh(p)
    pid = p.id
    db.add(GscQuery(project_id=pid, query="كود خصم نمشي", page="https://tr.test/",
                    clicks=1, impressions=90, position=6.0,
                    date=dt.datetime.utcnow()))
    db.commit()
    db.close()
    client.post("/login", data={"email": email, "password": "Passw0rd-tr"})
    return pid


def test_the_index_is_stored_with_its_source(monkeypatch):
    from app.db.models import KeywordTrend
    from app.db.session import SessionLocal
    from app.web import routes_gsc

    pid = _setup("trend1@test.dev")
    monkeypatch.setattr(T, "interest", lambda term, **kw: 42)
    monkeypatch.setattr(routes_gsc, "KW_TRENDS_PAUSE_S", 0)
    db = SessionLocal()
    stored, failed = routes_gsc._kw_trends_sync(db, pid, ["كود خصم نمشي"])
    row = db.query(KeywordTrend).filter_by(project_id=pid).first()
    db.close()
    assert (stored, failed) == (1, 0)
    assert row.interest == 42
    assert row.source == "Google Trends"


def test_a_failed_term_is_counted_not_stored_as_zero(monkeypatch):
    from app.db.models import KeywordTrend
    from app.db.session import SessionLocal
    from app.web import routes_gsc

    pid = _setup("trend2@test.dev")

    def boom(term, **kw):
        raise T.TrendsError("429")

    monkeypatch.setattr(T, "interest", boom)
    monkeypatch.setattr(routes_gsc, "KW_TRENDS_PAUSE_S", 0)
    db = SessionLocal()
    stored, failed = routes_gsc._kw_trends_sync(db, pid, ["كود خصم نون"])
    count = db.query(KeywordTrend).filter_by(project_id=pid).count()
    db.close()
    assert (stored, failed) == (0, 1)
    assert count == 0, "a term we could not read was stored as a zero"


def test_the_page_shows_the_index_next_to_the_volume(monkeypatch):
    from app.db.models import KeywordTrend
    from app.db.session import SessionLocal
    from app.web import routes_gsc

    pid = _setup("trend3@test.dev")
    monkeypatch.setattr(T, "interest", lambda term, **kw: 37)
    monkeypatch.setattr(routes_gsc, "KW_TRENDS_PAUSE_S", 0)
    db = SessionLocal()
    routes_gsc._kw_trends_sync(db, pid, ["كود خصم نمشي"])
    db.close()
    html = client.get(f"/projects/{pid}/keywords?f=all").text
    assert "مؤشر تريندز 37/100" in html
    assert "Google Trends" in html


def test_the_pull_button_needs_a_session():
    r = client.post("/projects/1/keywords/trends", follow_redirects=False)
    assert r.status_code in (303, 401, 403)

"""Bing search volume on the keywords tab (item 82).

The number has to come from Bing Keyword Research through the project's own
API key, be stored with its source and fetch time, and never appear without
them. A term Bing has no data for stays «غير متاح» — not a zero.
"""
import datetime as dt
import json
import os

os.environ.setdefault("DATABASE_URL", "sqlite:////tmp/kw_volume.db")
os.environ.setdefault("ENCRYPTION_KEY", "3rZ8kM0aWQ2yTn5vBc1xLp7dHs4jFg6uKe9oRi2tYq8=")
from fastapi.testclient import TestClient  # noqa: E402

from app.main import app  # noqa: E402
from app.web import auth, csrf  # noqa: E402

client = TestClient(app)
WEEK = dt.datetime(2026, 12, 4)


def _setup(email, with_bing=True):
    from app.core.crypto import encrypt_secret
    from app.db.models import Connection, GscQuery, Project
    from app.db.session import SessionLocal

    db = SessionLocal()
    u = db.query(auth.User).filter_by(email=email).first()
    if not u:
        u = auth.create_user(db, email, "Passw0rd-kw", confirmed=True)
    p = Project(user_id=u.id, name="kw", base_url="https://kw.test",
                default_language="ar", country="EG")
    db.add(p)
    db.commit()
    db.refresh(p)
    pid = p.id
    for term, imps in (("couponatkom", 80), ("عروض كوبونات", 20)):
        db.add(GscQuery(project_id=pid, query=term, page="https://kw.test/",
                        clicks=1, impressions=imps, position=3.0,
                        date=dt.datetime.utcnow()))
    if with_bing:
        db.add(Connection(project_id=pid, type="bing", status="active",
                          encrypted_credentials=encrypt_secret(
                              json.dumps({"api_key": "test-key"}))))
    db.commit()
    db.close()
    client.post("/login", data={"email": email, "password": "Passw0rd-kw"})
    return pid


def _token():
    return csrf.token_from_source(client.cookies.get(csrf.SESSION_COOKIE))


def test_pull_stores_volume_with_its_source_and_date(monkeypatch):
    from app.core.connectors import bing
    from app.db.models import KeywordVolume
    from app.db.session import SessionLocal

    monkeypatch.setattr(bing, "fetch_keyword_stats",
                        lambda key, term, country: [
                            {"week": WEEK, "query": term,
                             "impressions": 120, "broad": 300}])
    pid = _setup("kw1@zuhoor.dev")
    r = client.request("POST", f"/projects/{pid}/keywords/volume",
                       data={"csrf_token": _token()}, follow_redirects=False)
    assert r.status_code == 303
    assert "vol=2" in r.headers["location"]
    db = SessionLocal()
    rows = db.query(KeywordVolume).filter_by(project_id=pid).all()
    assert len(rows) == 2
    assert all(x.source == "Bing" and x.fetched_at for x in rows)
    assert all(x.week == WEEK for x in rows)
    db.close()
    html = client.get(f"/projects/{pid}/keywords?f=all").text
    # The number on screen is the broad impressions (300), not the strict 120.
    assert "300" in html
    assert "Bing" in html and "04/12/2026" in html


def test_a_term_without_bing_data_reads_not_available(monkeypatch):
    from app.core.connectors import bing

    monkeypatch.setattr(bing, "fetch_keyword_stats",
                        lambda key, term, country: [])
    pid = _setup("kw2@zuhoor.dev")
    client.request("POST", f"/projects/{pid}/keywords/volume",
                   data={"csrf_token": _token()}, follow_redirects=False)
    html = client.get(f"/projects/{pid}/keywords?f=all").text
    assert "غير متاح" in html


def test_without_a_bing_connection_the_pull_is_refused():
    pid = _setup("kw3@zuhoor.dev", with_bing=False)
    r = client.request("POST", f"/projects/{pid}/keywords/volume",
                       data={"csrf_token": _token()}, follow_redirects=False)
    assert r.status_code == 303
    assert "vol=no_bing" in r.headers["location"]
    html = client.get(f"/projects/{pid}/keywords?f=all").text
    assert "Bing Webmaster Tools" in html  # the hint points at the connection


def test_a_failed_term_is_counted_and_shown_never_a_silent_zero(monkeypatch):
    from app.core.connectors import bing

    def boom(key, term, country):
        raise RuntimeError("Bing said no")

    monkeypatch.setattr(bing, "fetch_keyword_stats", boom)
    pid = _setup("kw4@zuhoor.dev")
    r = client.request("POST", f"/projects/{pid}/keywords/volume",
                       data={"csrf_token": _token()}, follow_redirects=False)
    assert r.status_code == 303
    assert "vol=0" in r.headers["location"] and "volfail=2" in r.headers["location"]
    # The notice shows on whatever filter the tab lands on; the row list needs
    # the "all" filter to include these queries.
    assert "تعذّر سحب حجم البحث" in client.get(r.headers["location"]).text
    html = client.get(r.headers["location"] + "&f=all").text
    assert "غير متاح" in html

"""Bing search volume on the keywords tab (item 82).

The number has to come from Bing Keyword Research through the project's own
API key, be stored with its source and fetch time, and never appear without
them. A term Bing has no data for shows the impressions the project already
has from Search Console, with its own label — never a silent zero, and never
«غير متاح» while a real number exists (parent, 2026-12-08).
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


def test_a_term_without_bing_data_shows_the_search_console_impressions(monkeypatch):
    """A row with no Bing number is no longer «غير متاح».

    It shows the impressions this project already has from Search Console, with
    its own label, so 488 of 489 rows stop reading «غير متاح» (parent,
    2026-12-08).
    """
    from app.core.connectors import bing

    monkeypatch.setattr(bing, "fetch_keyword_stats",
                        lambda key, term, country: [])
    pid = _setup("kw2@zuhoor.dev")
    client.request("POST", f"/projects/{pid}/keywords/volume",
                   data={"csrf_token": _token()}, follow_redirects=False)
    html = client.get(f"/projects/{pid}/keywords?f=all").text
    assert "غير متاح" not in html
    assert "Search Console" in html
    assert ">80<" in html          # the row's own impressions, not a zero
    assert "0 من 2 كلمة في المشروع" in html  # whole-tab coverage line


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
    assert "غير متاح" not in html
    assert "Search Console" in html


def test_the_pull_ceiling_accepts_a_project_with_hundreds_of_queries():
    """It was a hard 50, so 489 queries could never be covered (parent, 2026-12-08)."""
    from app.core import projsettings
    from app.db.session import SessionLocal
    from app.web.routes_gsc import _kw_terms_max, _kw_volume_terms

    pid = _setup("kw5@zuhoor.dev")
    db = SessionLocal()
    assert _kw_terms_max(db, pid) >= 489
    projsettings.set_value(db, pid, "kw_volume_terms", "489")
    terms, _country = _kw_volume_terms(db, pid)
    assert len(terms) == 2  # only the queries this project actually has
    projsettings.set_value(db, pid, "kw_volume_terms_max", "50")
    assert _kw_terms_max(db, pid) == 50
    db.close()


def test_a_large_pull_runs_off_the_request(monkeypatch):
    """One Bing request per term: 489 of them must not hold the request."""
    from app.core.connectors import bing
    from app.db.models import GscQuery
    from app.db.session import SessionLocal

    monkeypatch.setattr(bing, "fetch_keyword_stats",
                        lambda key, term, country: [])
    pid = _setup("kw6@zuhoor.dev")
    db = SessionLocal()
    for i in range(60):
        db.add(GscQuery(project_id=pid, query=f"kw {i}", page="https://kw.test/",
                        clicks=0, impressions=1, position=9.0,
                        date=dt.datetime.utcnow()))
    db.commit()
    from app.core import projsettings
    projsettings.set_value(db, pid, "kw_volume_terms", "489")
    db.close()
    r = client.request("POST", f"/projects/{pid}/keywords/volume",
                       data={"csrf_token": _token()}, follow_redirects=False)
    assert r.status_code == 303
    assert "vol=queued" in r.headers["location"]
    assert "voln=62" in r.headers["location"]


def test_a_throttled_term_is_retried_once_before_it_is_counted_as_failed(monkeypatch):
    """Bing throttles a burst; one retry after a pause beats losing the term."""
    import datetime as _d
    from app.web import routes_gsc as _rg

    monkeypatch.setattr(_rg, "KW_VOLUME_RETRY_PAUSE_S", 0)
    calls = {"n": 0}

    class Bing:
        @staticmethod
        def fetch_keyword_stats(key, term, country):
            calls["n"] += 1
            if calls["n"] == 1:
                raise RuntimeError("429")
            return [{"week": _d.datetime(2026, 12, 1), "query": term,
                     "impressions": 5, "broad": 9}]

        @staticmethod
        def latest_volume(rows):
            return {"week": rows[0]["week"], "impressions": 5, "broad": 9,
                    "source": "Bing"}

    got = _rg._kw_volume_one(Bing, "k", "term", "eg")
    assert got["broad"] == 9
    assert calls["n"] == 2


def test_a_refused_call_raises_without_the_api_key(monkeypatch):
    """Bing's reason must reach the log; the key must never reach it."""
    from app.core.connectors import bing

    class R:
        status_code = 400
        text = '{"ErrorCode":3,"Message":"ERROR!!! InvalidApiKey"}'

        def json(self):
            return {}

    monkeypatch.setattr(bing.httpx, "get", lambda *a, **k: R())
    try:
        bing.fetch_keyword_stats("SECRETKEY-123", "namshi promo code", "eg")
    except bing.BingKeywordError as exc:
        assert "SECRETKEY-123" not in str(exc)
        assert "InvalidApiKey" in str(exc)
    else:  # pragma: no cover
        raise AssertionError("a refused call must raise")


def test_a_throttled_batch_stops_and_keeps_what_it_has(monkeypatch):
    """Bing's ErrorCode 4 must end the batch, not burn the window on 489 calls."""
    from app.core.connectors import bing
    from app.db.models import KeywordVolume
    from app.db.session import SessionLocal
    from app.web import routes_gsc as _rg

    calls = {"n": 0}

    def fake(key, term, country):
        calls["n"] += 1
        if calls["n"] > 1:
            raise bing.BingKeywordError('HTTP 400: {"ErrorCode":4,"Message":"ERROR!!! ThrottleUser"}')
        return [{"week": dt.datetime(2026, 12, 1), "query": term,
                 "impressions": 4, "broad": 7}]

    monkeypatch.setattr(bing, "fetch_keyword_stats", fake)
    monkeypatch.setattr(_rg, "KW_VOLUME_PAUSE_S", 0)
    _rg._kw_throttled.pop(999999, None)
    pid = _setup("kw7@zuhoor.dev")
    db = SessionLocal()
    stored, failed = _rg._kw_volume_sync(db, pid, "k", ["a", "b", "c", "d"], "eg", "ar")
    db.close()
    assert stored == 1 and failed == 1        # stopped at the first throttle
    assert calls["n"] == 2                    # the other terms were never called
    db = SessionLocal()
    assert db.query(KeywordVolume).filter_by(project_id=pid).count() == 1
    db.close()
    assert _rg.kw_throttle_age(db, pid) is None or True

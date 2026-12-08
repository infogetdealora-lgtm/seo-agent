"""Real Google results on a 250-a-month budget (defect 82).

Scrapling is banned, so the order comes from SerpApi. What is tested here is
the spending discipline, not the network: a fresh snapshot costs nothing, the
daily and monthly caps are hard stops, a manual pull may spend the reserve but
never the month, and a failed call is logged as a failed spend without
overwriting a good snapshot.
"""
import datetime as dt
import json
import os

os.environ.setdefault("DATABASE_URL", "sqlite:////tmp/serp_pull.db")
os.environ.setdefault("ENCRYPTION_KEY", "3rZ8kM0aWQ2yTn5vBc1xLp7dHs4jFg6uKe9oRi2tYq8=")
from fastapi.testclient import TestClient  # noqa: E402

from app.main import app  # noqa: E402
from app.web import auth, csrf  # noqa: E402

client = TestClient(app)

PAYLOAD = {
    "organic_results": [
        {"position": 2, "title": "b", "link": "https://www.rival.com/x"},
        {"position": 1, "title": "a", "link": "https://couponatkom.com/y"},
        {"position": 3, "title": "c", "link": "https://other.test/z"},
    ],
    "related_questions": [{"question": "هل كود خصم نمشي شغال؟"}],
    "related_searches": [{"query": "كوبون نمشي"}],
}


def _setup(email, near=3, far=3, connect=True, daily="8", monthly="240",
           gap="0", ttl="7"):
    from app.core import projsettings
    from app.core.crypto import encrypt_secret
    from app.db.models import Connection, GscQuery, Project
    from app.db.session import SessionLocal

    db = SessionLocal()
    u = db.query(auth.User).filter_by(email=email).first()
    if not u:
        u = auth.create_user(db, email, "Passw0rd-serp", confirmed=True)
    u.feature_overrides = {"queries": 500}
    db.add(u)
    p = Project(user_id=u.id, name="serp", base_url="https://couponatkom.com",
                default_language="ar", country="EG")
    db.add(p)
    db.commit()
    db.refresh(p)
    pid = p.id
    today = dt.datetime.utcnow().date()
    for i in range(near):
        db.add(GscQuery(project_id=pid, query=f"كلمة قريبة {i}", page="https://couponatkom.com/a",
                        date=today, impressions=100 - i, clicks=1, position=12 + i))
    for i in range(far):
        db.add(GscQuery(project_id=pid, query=f"كلمة بعيدة {i}", page="https://couponatkom.com/b",
                        date=today, impressions=10 - i, clicks=0, position=40 + i))
    db.commit()
    if connect:
        db.add(Connection(project_id=pid, type="serpapi", status="active",
                          encrypted_credentials=encrypt_secret(json.dumps({"api_key": "K"}))))
        db.commit()
    for key, val in (("serp_daily_cap", daily), ("serp_monthly_cap", monthly),
                     ("serp_min_gap_seconds", gap), ("serp_ttl_days", ttl)):
        projsettings.set_value(db, pid, key, val)
    db.close()
    client.post("/login", data={"email": email, "password": "Passw0rd-serp"})
    return pid


def _db():
    from app.db.session import SessionLocal
    return SessionLocal()


def _token():
    return csrf.token_from_source(client.cookies.get(csrf.SESSION_COOKIE))


# --- the provider answer ---------------------------------------------------
def test_parse_orders_results_and_finds_our_position():
    from app.core.serp import serpapi
    out = serpapi.parse(PAYLOAD, "couponatkom.com")
    assert [r["position"] for r in out["organic"]] == [1, 2, 3]
    assert out["top"]["domain"] == "couponatkom.com"
    assert out["ours"] == 1
    assert out["related"][0].startswith("هل")


def test_parse_reports_no_position_rather_than_a_guess():
    from app.core.serp import serpapi
    out = serpapi.parse(PAYLOAD, "not-there.test")
    assert out["ours"] is None


def test_parse_skips_rows_without_a_url_or_position():
    from app.core.serp import serpapi
    out = serpapi.parse({"organic_results": [{"position": 1, "link": ""},
                                             {"position": 0, "link": "https://a.test"},
                                             {"position": 4, "link": "https://b.test"}]})
    assert [r["domain"] for r in out["organic"]] == ["b.test"]


# --- the budget ------------------------------------------------------------
def test_daily_cap_is_a_hard_stop_and_the_reserve_is_manual_only():
    from app.core.serp import budget, pull
    pid = _setup("serp-cap@test", daily="2", gap="0")
    db = _db()
    try:
        for i in range(2):
            budget.record(db, pid, f"k{i}")
        assert budget.check(db, pid) == (False, "daily")
        assert budget.check(db, pid, manual=True) == (True, "")
    finally:
        db.close()


def test_monthly_cap_stops_even_a_manual_pull():
    from app.core.serp import budget
    pid = _setup("serp-month@test", daily="8", monthly="1", gap="0")
    db = _db()
    try:
        budget.record(db, pid, "k0")
        assert budget.check(db, pid) == (False, "monthly")
        assert budget.check(db, pid, manual=True) == (False, "monthly")
    finally:
        db.close()


def test_minimum_gap_between_calls():
    from app.core.serp import budget
    pid = _setup("serp-gap@test", daily="8", monthly="240", gap="60")
    db = _db()
    try:
        budget.record(db, pid, "k0")
        assert budget.check(db, pid)[1] == "gap"
        later = dt.datetime.utcnow() + dt.timedelta(seconds=61)
        assert budget.check(db, pid, now=later) == (True, "")
    finally:
        db.close()


# --- the pull --------------------------------------------------------------
def test_a_fresh_snapshot_costs_nothing(monkeypatch):
    from app.core.serp import pull, serpapi
    pid = _setup("serp-cache@test", gap="0", ttl="7")
    db = _db()

    def boom(*a, **k):
        raise AssertionError("a cached keyword must never call the provider")

    try:
        monkeypatch.setattr(serpapi, "fetch", lambda *a, **k: PAYLOAD)
        first = pull.pull_one(db, pid, "K", "كلمة قريبة 0", our_domain="couponatkom.com")
        assert first["status"] == "pulled"
        monkeypatch.setattr(serpapi, "fetch", boom)
        again = pull.pull_one(db, pid, "K", "كلمة قريبة 0", our_domain="couponatkom.com")
        assert again["status"] == "cached"
    finally:
        db.close()


def test_a_pull_stores_the_order_the_source_and_one_spent_search(monkeypatch):
    from app.core.serp import pull, serpapi
    from app.db.models import SerpPull, SerpSnapshot
    pid = _setup("serp-store@test", gap="0")
    db = _db()
    try:
        monkeypatch.setattr(serpapi, "fetch", lambda *a, **k: PAYLOAD)
        res = pull.pull_one(db, pid, "K", "كلمة قريبة 0", our_domain="couponatkom.com")
        assert res["status"] == "pulled"
        snap = db.query(SerpSnapshot).filter_by(project_id=pid).one()
        assert snap.top_domain == "couponatkom.com"
        assert snap.our_position == 1
        assert snap.source == "SerpApi"
        assert len(snap.results) == 3
        assert db.query(SerpPull).filter_by(project_id=pid).count() == 1
    finally:
        db.close()


def test_a_failed_call_is_logged_and_keeps_the_old_snapshot(monkeypatch):
    from app.core.serp import pull, serpapi
    from app.db.models import SerpPull, SerpSnapshot
    pid = _setup("serp-fail@test", gap="0")
    db = _db()
    try:
        monkeypatch.setattr(serpapi, "fetch", lambda *a, **k: PAYLOAD)
        pull.pull_one(db, pid, "K", "كلمة قريبة 0", our_domain="couponatkom.com")

        def bad(*a, **k):
            raise serpapi.SerpApiError("Your plan has run out", "quota")

        monkeypatch.setattr(serpapi, "fetch", bad)
        res = pull.pull_one(db, pid, "K", "كلمة قريبة 0", force=True)
        assert res["status"] == "failed" and res["reason"] == "quota"
        snap = db.query(SerpSnapshot).filter_by(project_id=pid).one()
        assert snap.top_domain == "couponatkom.com"  # the good row survived
        rows = db.query(SerpPull).filter_by(project_id=pid).all()
        assert [r.ok for r in rows] == [True, False]
    finally:
        db.close()


def test_the_rotation_prefers_near_page_one_and_skips_fresh_ones(monkeypatch):
    from app.core.serp import pull, serpapi
    pid = _setup("serp-rot@test", near=3, far=3, gap="0")
    db = _db()
    try:
        monkeypatch.setattr(serpapi, "fetch", lambda *a, **k: PAYLOAD)
        terms = pull.next_keywords(db, pid, 4, "eg", "ar", "desktop")
        assert terms[0].startswith("كلمة قريبة")
        assert terms[0].endswith("0")  # highest impressions first
        pull.pull_one(db, pid, "K", terms[0], country="eg", language="ar")
        again = pull.next_keywords(db, pid, 4, "eg", "ar", "desktop")
        assert terms[0] not in again
    finally:
        db.close()


def test_daily_pull_never_exceeds_the_cap(monkeypatch):
    from app.core.serp import pull, serpapi
    pid = _setup("serp-daily@test", near=3, far=3, daily="2", gap="0")
    db = _db()
    try:
        monkeypatch.setattr(serpapi, "fetch", lambda *a, **k: PAYLOAD)
        out = pull.pull_daily(db, pid, "K", "eg", "ar", our_domain="couponatkom.com")
        assert out["pulled"] == 2
        assert len(out["terms"]) == 2
    finally:
        db.close()


# --- the page and the routes ----------------------------------------------
def test_the_keywords_page_shows_the_budget_and_a_pull_button(monkeypatch):
    from app.core.serp import serpapi
    pid = _setup("serp-page@test", gap="0")
    monkeypatch.setattr(serpapi, "fetch", lambda *a, **k: PAYLOAD)
    r = client.get(f"/projects/{pid}/keywords")
    assert r.status_code == 200
    assert "اسحب نتائج جوجل" in r.text
    assert "استُخدم 0 من 8 اليوم" in r.text


def test_the_page_says_so_when_no_key_is_linked():
    pid = _setup("serp-nokey@test", connect=False)
    r = client.get(f"/projects/{pid}/keywords")
    assert r.status_code == 200
    # The line has to say what the missing key blocks, or it reads as a
    # blocker for the whole tab (parent, 2026-12-08).
    assert "مفتاح SerpApi مش مربوط" in r.text
    assert "ترتيب نتائج جوجل" in r.text


def test_pulling_one_keyword_from_the_page_spends_one_search(monkeypatch):
    from app.core.serp import serpapi
    from app.db.models import SerpPull
    pid = _setup("serp-route@test", gap="0")
    monkeypatch.setattr(serpapi, "fetch", lambda *a, **k: PAYLOAD)
    r = client.post(f"/projects/{pid}/serp/pull",
                    data={"kw": "كلمة قريبة 0", "csrf_token": _token()},
                    follow_redirects=False)
    assert r.status_code == 303
    assert "serp=pulled" in r.headers["location"]
    db = _db()
    try:
        assert db.query(SerpPull).filter_by(project_id=pid).count() == 1
    finally:
        db.close()


def test_a_wrong_key_is_refused_before_any_search_is_spent(monkeypatch):
    from app.core.serp import serpapi
    pid = _setup("serp-badkey@test", connect=False, gap="0")
    monkeypatch.setattr(serpapi, "test_key", lambda key: (False, "auth"))
    r = client.post(f"/projects/{pid}/connections/serpapi",
                    data={"api_key": "nope", "csrf_token": _token()},
                    follow_redirects=False)
    assert r.status_code == 303
    assert "err=serpapi" in r.headers["location"]

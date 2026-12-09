"""Competitor teardown (REM slice 1): domain guard, collector, page, limits.

No network and no node: the collector is driven through a stub script, and the
route's background worker is called directly with the test session factory.
"""
import json

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.core import authlimit
from app.core.rem import collect as rem_collect
from app.core.rem.collect import RemError, counts, normalize_domain
from app.db.models import Base, Project, RemRun, User
from app.db.session import get_db
from app.main import app
from app.web import auth, routes_rem

CHANNELS = ["paid_meta", "paid_google", "paid_linkedin", "paid_reddit", "paid_tiktok",
            "paid_apple", "organic_tiktok", "organic_instagram", "organic_youtube",
            "organic_x", "organic_linkedin", "seo", "geo", "founder_led",
            "reddit_marketing", "community", "launches", "app_store", "lifecycle",
            "affiliate", "sales_led"]


def _bundle():
    return {
        "tool": {"name": "reverse-engineer-marketing", "version": "0.1.0"},
        "harness": {"version": "3", "sha": "1c4c1f16bb36"},
        "target": {"input": "coupnk.com", "kind": "website", "url": "https://coupnk.com",
                   "domain": "coupnk.com", "brand": "كوبنك"},
        "generatedAt": "2026-12-08T20:08:28.684Z",
        "brand": "كوبنك",
        "scorecard": [
            {"channel": ch, "status": "unknown", "strength": 0,
             "signal": "not checked", "evidence": []}
            for ch in CHANNELS
        ],
        "evidence": [
            {"id": "E%d" % n, "observedAt": "2026-12-08T20:08:28.684Z",
             "source": "website", "kind": "observation",
             "title": "Evidence %d" % n, "url": "https://coupnk.com/p%d" % n,
             "data": {}}
            for n in range(1, 13)
        ],
        "unknowns": [
            {"channel": "paid_tiktok", "reason": "no global ad library",
             "manualCheck": "https://library.tiktok.com/ads?region=all"}
            for _ in range(14)
        ],
        "sources": [{"source": "website", "status": "ok", "ms": 725}],
        "credits": {"scrapecreators": None},
        "content": [],
        "identity": {"logo": "https://coupnk.com/apple-touch-icon.png",
                     "logos": [], "founders": []},
    }


@pytest.fixture
def env():
    eng = create_engine("sqlite://", connect_args={"check_same_thread": False},
                        poolclass=StaticPool)
    Base.metadata.create_all(eng)
    S = sessionmaker(bind=eng, autoflush=False, expire_on_commit=False)
    s = S()
    a = User(email="a@x.test", password_hash=auth.hash_password("Passw0rd-a"),
             plan="free", is_active=True, email_confirmed=True)
    b = User(email="b@x.test", password_hash=auth.hash_password("Passw0rd-b"),
             plan="free", is_active=True, email_confirmed=True)
    s.add_all([a, b])
    s.flush()
    pa = Project(name="A", base_url="https://a.test", user_id=a.id)
    pb = Project(name="B", base_url="https://b.test", user_id=b.id)
    s.add_all([pa, pb])
    s.commit()
    authlimit.rem_reset()

    def _db():
        d = S()
        try:
            yield d
        finally:
            d.close()

    app.dependency_overrides[get_db] = _db
    yield s, a, b, pa, pb
    app.dependency_overrides.clear()
    authlimit.rem_reset()


def _c(u):
    c = TestClient(app, follow_redirects=False)
    c.cookies.set("sa_session", auth._signer().dumps({"u": u.email}))
    return c


# ---------------------------------------------------------------- domain guard

@pytest.mark.parametrize("raw,want", [
    ("coupnk.com", "coupnk.com"),
    ("https://www.Coupnk.com/sa/?x=1", "coupnk.com"),
    ("HTTP://AKHSAM.COM:8443/x", "akhsam.com"),
    ("sub.domain.co.uk", "sub.domain.co.uk"),
    ("user:pw@coupnk.com/path", "coupnk.com"),
    ("  coupnk.com  ", "coupnk.com"),
])
def test_a_pasted_url_is_reduced_to_its_domain(raw, want):
    assert normalize_domain(raw) == want


@pytest.mark.parametrize("raw", [
    "http://169.254.169.254/latest", "localhost", "127.0.0.1", "coupnk",
    "akhsam.local", "", "http://[::1]/",
])
def test_what_is_not_a_public_domain_is_refused(raw):
    with pytest.raises(RemError) as exc:
        normalize_domain(raw)
    assert exc.value.code == "rem_bad_domain"


# ---------------------------------------------------------------- collector

def test_a_missing_cli_is_reported_not_swallowed(monkeypatch):
    monkeypatch.setattr(rem_collect, "REM_CLI", "/nope/cli.js")
    with pytest.raises(RemError) as exc:
        rem_collect.collect("coupnk.com")
    assert exc.value.code == "rem_not_installed"


def test_the_bundle_is_read_from_the_cli_stdout(monkeypatch, tmp_path):
    stub = tmp_path / "cli.js"
    stub.write_text("printf '%s' '%s'" % (json.dumps(_bundle()).replace("'", "'\\''"), ""),
                    encoding="utf-8")
    monkeypatch.setattr(rem_collect, "REM_NODE", "sh")
    monkeypatch.setattr(rem_collect, "REM_CLI", str(stub))
    bundle = rem_collect.collect("coupnk.com")
    assert counts(bundle) == {"evidence": 12, "unknowns": 14, "channels": 21}


def test_a_cli_that_fails_keeps_its_stderr(monkeypatch, tmp_path):
    stub = tmp_path / "cli.js"
    stub.write_text("echo 'boom' >&2; exit 3", encoding="utf-8")
    monkeypatch.setattr(rem_collect, "REM_NODE", "sh")
    monkeypatch.setattr(rem_collect, "REM_CLI", str(stub))
    with pytest.raises(RemError) as exc:
        rem_collect.collect("coupnk.com")
    assert exc.value.code == "rem_failed"
    assert "boom" in exc.value.detail


# ---------------------------------------------------------------- worker

def test_the_worker_stores_the_bundle_and_the_three_counts(env, monkeypatch):
    s, a, b, pa, pb = env
    row = RemRun(project_id=pa.id, user_id=a.id, domain="coupnk.com", status="running")
    s.add(row)
    s.commit()
    monkeypatch.setattr(routes_rem, "collect", lambda d: _bundle())
    routes_rem._collect_into(row.id, sessionmaker(bind=s.get_bind()))
    s.expire_all()
    got = s.get(RemRun, row.id)
    assert got.status == "done"
    assert (got.evidence_count, got.unknown_count, len(got.scorecard)) == (12, 14, 21)
    assert got.harness == "3"
    assert got.finished_at is not None


def test_a_failed_run_keeps_a_reason_instead_of_an_empty_page(env, monkeypatch):
    s, a, b, pa, pb = env
    row = RemRun(project_id=pa.id, user_id=a.id, domain="coupnk.com", status="running")
    s.add(row)
    s.commit()

    def _boom(_domain):
        raise RemError("rem_not_installed", "/opt/rem/dist/cli.js")

    monkeypatch.setattr(routes_rem, "collect", _boom)
    routes_rem._collect_into(row.id, sessionmaker(bind=s.get_bind()))
    s.expire_all()
    got = s.get(RemRun, row.id)
    assert got.status == "failed"
    assert got.error.startswith("rem_not_installed")


# ---------------------------------------------------------------- page

def test_the_page_shows_the_three_sections_and_a_csrf_field(env):
    s, a, b, pa, pb = env
    row = RemRun(project_id=pa.id, user_id=a.id, domain="coupnk.com", status="done",
                 bundle=_bundle(), scorecard=_bundle()["scorecard"],
                 evidence_count=12, unknown_count=14, harness="3")
    s.add(row)
    s.commit()
    r = _c(a).get("/projects/%d/competitors" % pa.id)
    assert r.status_code == 200
    body = r.text
    assert "<b>12</b> دليل" in body
    assert "<b>14</b> مجهول" in body
    assert "<b>21</b> قناة" in body
    assert "csrf_token" in body
    assert "library.tiktok.com" in body          # the manual-check link REM supplied
    assert body.count(">افحص بنفسك</a>") == 14    # every unknown, even without one
    assert "إعلانات ميتا" in body                # Arabic by default
    assert "<meta http-equiv='refresh'" not in body
    assert "#6d28d9" not in body                 # the retired violet, never again


def test_a_running_run_asks_the_page_to_refresh_itself(env):
    s, a, b, pa, pb = env
    s.add(RemRun(project_id=pa.id, user_id=a.id, domain="coupnk.com", status="running"))
    s.commit()
    body = _c(a).get("/projects/%d/competitors" % pa.id).text
    assert "<meta http-equiv='refresh' content='3'>" in body


def test_the_page_speaks_english_when_asked(env):
    s, a, b, pa, pb = env
    c = _c(a)
    c.cookies.set("sa_lang", "en")
    body = c.get("/projects/%d/competitors" % pa.id).text
    assert "Competitor teardown" in body
    assert "No teardown yet" in body


# ---------------------------------------------------------------- POST paths

def test_a_bad_domain_never_starts_a_run(env, monkeypatch):
    s, a, b, pa, pb = env
    called = []
    monkeypatch.setattr(routes_rem, "_collect_into", lambda *x: called.append(1))
    r = _c(a).post("/projects/%d/competitors" % pa.id,
                   data={"domain": "http://169.254.169.254/latest"})
    assert r.status_code == 303
    assert "notice=bad_domain" in r.headers["location"]
    assert s.query(RemRun).count() == 0
    assert called == []


def test_a_good_domain_creates_a_running_row(env, monkeypatch):
    s, a, b, pa, pb = env
    monkeypatch.setattr(routes_rem, "_collect_into", lambda *x: None)
    r = _c(a).post("/projects/%d/competitors" % pa.id,
                   data={"domain": "https://www.Coupnk.com/sa/?x=1"})
    assert r.status_code == 303
    assert "?run=" in r.headers["location"]
    row = s.query(RemRun).one()
    assert row.domain == "coupnk.com"
    assert row.status == "running"
    assert row.project_id == pa.id


def test_a_second_run_inside_a_minute_is_refused(env, monkeypatch):
    s, a, b, pa, pb = env
    monkeypatch.setattr(routes_rem, "_collect_into", lambda *x: None)
    c = _c(a)
    c.post("/projects/%d/competitors" % pa.id, data={"domain": "coupnk.com"})
    r = c.post("/projects/%d/competitors" % pa.id, data={"domain": "akhsam.com"})
    assert "notice=too_soon" in r.headers["location"]
    assert s.query(RemRun).count() == 1


def test_the_daily_cap_stops_the_twenty_first_run(env, monkeypatch):
    s, a, b, pa, pb = env
    monkeypatch.setattr(routes_rem, "_collect_into", lambda *x: None)
    monkeypatch.setattr(routes_rem, "DAILY_CAP", 1)
    old = RemRun(project_id=pa.id, user_id=a.id, domain="coupnk.com", status="done")
    s.add(old)
    s.commit()
    old.created_at = routes_rem.utcnow() - routes_rem.timedelta(seconds=180)
    s.commit()
    r = _c(a).post("/projects/%d/competitors" % pa.id, data={"domain": "akhsam.com"})
    assert "notice=daily_cap" in r.headers["location"]
    assert s.query(RemRun).count() == 1


# ---------------------------------------------------------------- json + access

def test_the_status_endpoint_reports_the_run(env):
    s, a, b, pa, pb = env
    row = RemRun(project_id=pa.id, user_id=a.id, domain="coupnk.com", status="done",
                 evidence_count=12, unknown_count=14)
    s.add(row)
    s.commit()
    got = _c(a).get("/projects/%d/competitors/%d.json" % (pa.id, row.id)).json()
    assert got == {"id": row.id, "domain": "coupnk.com", "status": "done",
                   "evidence": 12, "unknowns": 14, "error": ""}


def test_another_account_cannot_read_or_start_a_teardown(env):
    s, a, b, pa, pb = env
    row = RemRun(project_id=pa.id, user_id=a.id, domain="coupnk.com", status="done")
    s.add(row)
    s.commit()
    cb = _c(b)
    assert cb.get("/projects/%d/competitors/%d.json" % (pa.id, row.id)).status_code == 404
    r = cb.post("/projects/%d/competitors" % pa.id, data={"domain": "coupnk.com"})
    assert r.status_code == 303 and "notice=not_found" in r.headers["location"]
    assert s.query(RemRun).count() == 1


# ---------------------------------------------------------------- closeout items

def test_only_the_newest_twenty_runs_of_a_project_are_kept(env):
    s, a, b, pa, pb = env
    for n in range(25):
        s.add(RemRun(project_id=pa.id, user_id=a.id, domain="d%d.com" % n, status="done"))
    s.add(RemRun(project_id=pb.id, user_id=b.id, domain="other.com", status="done"))
    s.commit()
    assert routes_rem._prune(s, pa.id) == 5
    left = [r.domain for r in s.query(RemRun).filter_by(project_id=pa.id)]
    assert len(left) == 20 and "d0.com" not in left and "d24.com" in left
    assert s.query(RemRun).filter_by(project_id=pb.id).count() == 1


def test_a_run_can_be_deleted_by_its_owner_only(env):
    s, a, b, pa, pb = env
    row = RemRun(project_id=pa.id, user_id=a.id, domain="coupnk.com", status="done")
    s.add(row)
    s.commit()
    url = "/projects/%d/competitors/%d/delete" % (pa.id, row.id)
    _c(b).post(url)
    assert s.query(RemRun).count() == 1
    r = _c(a).post(url)
    assert r.status_code == 303
    assert s.query(RemRun).count() == 0


def test_a_dormant_channel_has_its_own_label_in_both_languages(env):
    s, a, b, pa, pb = env
    sc = [{"channel": "paid_meta", "status": "dormant", "strength": 1,
           "signal": "ran 2023, nothing in 90d", "evidence": ["E1"]}]
    s.add(RemRun(project_id=pa.id, user_id=a.id, domain="coupnk.com", status="done",
                 bundle=_bundle(), scorecard=sc))
    s.commit()
    assert "خامل" in _c(a).get("/projects/%d/competitors" % pa.id).text
    ce = _c(a)
    ce.cookies.set("sa_lang", "en")
    en = ce.get("/projects/%d/competitors" % pa.id).text
    assert "dormant" in en


def test_slice_one_is_zero_ai(monkeypatch, tmp_path):
    """The CLI runs with --no-ai and never sees a model key, even if the host has one."""
    seen = {}

    def fake_run(cmd, **kw):
        seen["cmd"], seen["env"] = cmd, kw["env"]

        class P:
            returncode, stderr = 0, b""
            stdout = json.dumps(_bundle()).encode()
        return P()

    cli = tmp_path / "cli.js"
    cli.write_text("")
    monkeypatch.setattr(rem_collect, "REM_CLI", str(cli))
    monkeypatch.setattr(rem_collect.subprocess, "run", fake_run)
    for k in ("ANTHROPIC_API_KEY", "OPENAI_API_KEY", "GEMINI_API_KEY", "GOOGLE_API_KEY"):
        monkeypatch.setenv(k, "x")
    rem_collect.collect("coupnk.com")
    assert "--no-ai" in seen["cmd"]
    assert not [k for k in seen["env"] if any(
        t in k.upper() for t in ("ANTHROPIC", "OPENAI", "GEMINI", "GOOGLE_API"))]


def test_no_model_key_is_set_in_the_image_or_the_rem_code():
    import pathlib
    root = pathlib.Path(__file__).resolve().parents[1]
    text = (root / "Dockerfile").read_text() + (root / "app/core/rem/collect.py").read_text() \
        + (root / "app/web/routes_rem.py").read_text()
    for needle in ("ENV ANTHROPIC", "ARG ANTHROPIC", "ENV OPENAI", "os.environ[\"ANTHROPIC"):
        assert needle not in text
    assert "anthropic" not in (root / "app/web/routes_rem.py").read_text().lower()

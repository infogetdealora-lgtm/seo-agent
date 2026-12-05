"""Weekly published-code audit: extraction off the real markup, the four
checks, evidence tiers, alerts and the run lifecycle.

Markup fixtures mirror the live couponatkom store pages (read 2026-12-03), so
a template change on the site shows up here as a failure instead of as a
silently empty audit.
"""
import datetime as dt

import httpx
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.codes import checks, collect, evidence, report, weekly
from app.db.models import (Alert, Base, CodeCheck, CodeCheckRun, CodePage,
                           CouponCode, Project, User)

# The audit pipeline computes evidence ages from the local calendar date
# (evidence.age_days defaults to dt.date.today()), so the fixture builds
# its dates on the same basis.
TODAY = dt.date.today()


def _d(days_ago):
    return TODAY - dt.timedelta(days=days_ago)


def _dmY(days_ago):
    d = _d(days_ago)
    return f"{d.day:02d}/{d.month:02d}/{d.year}"


STORE_HTML = """
<html><body>
<section class="cphub-store-hero"><div class="cphub-store-hero-info">
  <span class="cphub-store-badge-verified">verified</span>
  <p>⚡ آخر تحديث للصفحة: {updated}</p>
</div></section>
<div class="cphub-store-coupons-feed">
  <article class="cphub-store-coupon-row js-coupon-row" data-type="code">
    <div class="cphub-coupon-row__content">
      <h3 class="cphub-coupon-row__title">
        <a href="https://couponatkom.com/go/3533/" data-code="YXXY1"
           data-store="نون السعودية" data-redirect-url="https://couponatkom.com/go/3533/">
           كود خصم نون YXXY1 للمتسوقين</a></h3>
      <div class="cphub-crow-terms-drawer" style="display:none">
        <p>تختلف شروط الكود (العملاء المؤهلون والمنتجات المشمولة) حسب المتجر وقد تتغير.</p></div>
    </div>
    <div class="cphub-coupon-row__action">
      <span class="cphub-crow-code-text">YXXY1</span>
      <a href="https://couponatkom.com/go/3533/" class="cphub-crow-visit-link"
         data-code="YXXY1" data-store="نون السعودية">المتابعة للمتجر</a>
    </div>
  </article>
  <article class="cphub-store-coupon-row js-coupon-row" data-type="code">
    <h3 class="cphub-coupon-row__title">
      <a href="https://couponatkom.com/go/3534/" data-code="MCX56"
         data-store="نون السعودية">كود MCX56</a></h3>
    <div class="cphub-crow-terms-drawer" style="display:none">
      <p>كود MCX56 صالح على الأجهزة فقط، حد أدنى للطلب 200 ريال، ولا يُجمع مع عروض أخرى.</p></div>
    <span class="cphub-crow-code-text">MCX56</span>
    <a href="https://couponatkom.com/go/3534/" class="cphub-crow-visit-link"
       data-code="MCX56" data-store="نون السعودية">المتابعة للمتجر</a>
  </article>
  <article class="cphub-store-coupon-row js-coupon-row" data-type="code">
    <h3 class="cphub-coupon-row__title">
      <a href="https://couponatkom.com/go/3535/" data-code="NG33"
         data-store="نون السعودية">كود NG33</a></h3>
    <span class="cphub-crow-code-text">NG33</span>
    <a href="https://couponatkom.com/go/3535/" class="cphub-crow-visit-link"
       data-code="NG33" data-store="نون السعودية">المتابعة للمتجر</a>
  </article>
  <article class="cphub-store-coupon-row js-coupon-row" data-type="deal">
    <h3 class="cphub-coupon-row__title">خصم مباشر 20%</h3>
  </article>
</div>
<section class="ctk-proof"><div class="ctk-proof__card">
  <figure class="ctk-proof__item">
    <img src="proof.jpg" alt="سلة">
    <figcaption>كود NG33 مقبول في سلة نون السعودية كضيف، تمت التجربة في {tested} .
      إجمالي السلة 39.95 ريال.</figcaption>
  </figure>
</div></section>
</body></html>
"""


def _store_html(updated_days=1, tested_days=2):
    t = _d(tested_days)
    months = ["يناير", "فبراير", "مارس", "أبريل", "مايو", "يونيو", "يوليو",
              "أغسطس", "سبتمبر", "أكتوبر", "نوفمبر", "ديسمبر"]
    return STORE_HTML.format(updated=_dmY(updated_days),
                             tested=f"{t.day} {months[t.month - 1]} {t.year}")


# ---------------------------------------------------------------- extraction

def test_extracts_codes_terms_and_dates_from_real_markup():
    data = collect.extract_occurrences(_store_html(), "https://x.com/store/نون-السعودية/",
                                       "https://x.com")
    assert data["lang"] == "ar"
    assert data["store_name"] == "نون السعودية"
    assert data["deal_rows"] == 1
    codes = {o["code"]: o for o in data["occurrences"]}
    assert set(codes) == {"YXXY1", "MCX56", "NG33"}
    assert codes["YXXY1"]["go_url"] == "https://couponatkom.com/go/3533/"
    # the live site ships one boilerplate drawer on every row: it must not count
    assert codes["YXXY1"]["terms_state"] == "generic"
    assert codes["MCX56"]["terms_state"] == "specific"
    assert evidence.parse_page_updated(data["page_updated_text"]) == _d(1)


def test_english_page_lang_and_page_date():
    data = collect.extract_occurrences(
        "<html><body><p>Page updated: 02/12/2026</p></body></html>",
        "https://x.com/en/store/noon-saudi-arabia/", "https://x.com")
    assert data["lang"] == "en"
    assert evidence.parse_page_updated(data["page_updated_text"]) == dt.date(2026, 12, 2)


def test_proof_dates_are_read_per_code():
    proofs = collect.proof_dates(_store_html(tested_days=2))
    assert proofs.get("NG33") == _d(2)


# ---------------------------------------------------------------- code as text

def test_code_is_text_accepts_the_visible_span():
    assert checks.code_is_text('<span class="cphub-crow-code-text">YXXY1</span>', "YXXY1")


def test_code_is_text_rejects_attribute_script_image_and_hidden():
    assert not checks.code_is_text(
        '<a data-code="YXXY1" href="/go/1/">copy</a>', "YXXY1")
    assert not checks.code_is_text(
        '<img alt="YXXY1" src="a.jpg">', "YXXY1")
    assert not checks.code_is_text(
        '<script>var c="YXXY1";</script>', "YXXY1")
    assert not checks.code_is_text(
        '<span class="cphub-crow-code-text" style="display:none">YXXY1</span>', "YXXY1")


# ---------------------------------------------------------------- page verdict

def test_page_verdict():
    ok = {"status": 200, "html": "<html></html>", "error": None}
    assert checks.page_verdict(ok, rows_found=3) == "ok"
    assert checks.page_verdict(ok, rows_found=0) == "soft404"
    assert checks.page_verdict(ok, rows_found=3, noindex=True) == "soft404"
    assert checks.page_verdict({"status": 404}, rows_found=0) == "missing"
    assert checks.page_verdict({"status": 503}, rows_found=0) == "error"
    assert checks.page_verdict({"status": 429}, rows_found=0) == "error"
    assert checks.page_verdict({"status": None, "error": "dns"}, rows_found=0) == "error"


def test_meta_noindex():
    assert checks.meta_noindex('<meta name="robots" content="noindex,follow">')
    assert not checks.meta_noindex('<meta name="robots" content="index,follow">')


# ---------------------------------------------------------------- link verdicts

class _FakeClient:
    def __init__(self, status=302, location=None, exc=None):
        self.status, self.location, self.exc = status, location, exc

    def get(self, url, follow_redirects=False):
        if self.exc:
            raise self.exc
        headers = {"location": self.location} if self.location else {}
        return httpx.Response(self.status, headers=headers,
                              request=httpx.Request("GET", url))


def test_link_ok_and_wrong_host():
    own = {"couponatkom.com"}
    r = checks.check_link(_FakeClient(302, "https://www.noon.com/"), "https://couponatkom.com/go/1/", own)
    assert r["ok"] and r["verdict"] == "ok" and r["host"] == "www.noon.com"
    r = checks.check_link(_FakeClient(302, "https://www.noon.com/"), "https://couponatkom.com/go/1/",
                          own, expected_host="www.namshi.com")
    assert not r["ok"] and r["verdict"] == "wrong_host"


def test_link_self_host_no_redirect_broken_and_error():
    own = {"couponatkom.com", "www.couponatkom.com"}
    assert checks.check_link(_FakeClient(302, "https://couponatkom.com/go/2/"),
                             "https://couponatkom.com/go/1/", own)["verdict"] == "self_host"
    assert checks.check_link(_FakeClient(200), "https://couponatkom.com/go/1/", own)["verdict"] == "no_redirect"
    assert checks.check_link(_FakeClient(404), "https://couponatkom.com/go/1/", own)["verdict"] == "broken"
    assert checks.check_link(_FakeClient(503), "https://couponatkom.com/go/1/", own)["verdict"] == "error"
    assert checks.check_link(_FakeClient(exc=httpx.ConnectError("x")),
                             "https://couponatkom.com/go/1/", own)["verdict"] == "error"


def test_store_probe_accepts_bot_walls():
    assert checks.check_store(_FakeClient(403), "noon.com")["ok"]
    assert checks.check_store(_FakeClient(200), "noon.com")["ok"]
    assert not checks.check_store(_FakeClient(404), "noon.com")["ok"]


# ---------------------------------------------------------------- evidence

def test_tiers_never_invent_a_date():
    assert evidence.tier_for(_d(3), _d(40)) == ("tested", _d(3))
    assert evidence.tier_for(None, _d(40)) == ("updated", _d(40))
    assert evidence.tier_for(None, None) == ("unverified", None)
    assert evidence.age_days(_d(31)) == 31


# ---------------------------------------------------------------- full run

@pytest.fixture()
def db():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False},
                           poolclass=StaticPool)
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine)
    s = Session()
    user = User(email="a@b.c", password_hash="x", is_active=True, email_confirmed=True)
    s.add(user)
    s.flush()
    project = Project(name="couponatkom", base_url="https://couponatkom.com",
                      user_id=user.id)
    s.add(project)
    s.commit()
    yield s, project
    s.close()


class _StubClient:
    def close(self):
        pass


def _patch(monkeypatch, pages, links=None, stores=None):
    links = links or {}
    stores = stores or {}

    def fake_fetch(client, url):
        if url in pages:
            return {"status": 200, "html": pages[url], "error": None, "final_url": url}
        return {"status": 404, "html": "", "error": None, "final_url": url}

    monkeypatch.setattr(checks, "fetch_page", fake_fetch)
    monkeypatch.setattr(checks, "check_link",
                        lambda c, go, own, expected_host="": links.get(
                            go, {"ok": True, "status": 302, "host": "www.noon.com",
                                 "verdict": "ok"}))
    monkeypatch.setattr(checks, "check_store",
                        lambda c, host: stores.get(host, {"ok": True, "status": 200,
                                                          "verdict": "ok"}))


def _run(session, project, **kw):
    run = CodeCheckRun(project_id=project.id)
    session.add(run)
    session.commit()
    return weekly.run_code_audit(session, project, run, our_delay=0, store_delay=0,
                                 client=_StubClient(), **kw)


def test_full_run_records_checks_and_alerts(db, monkeypatch):
    session, project = db
    base = "https://couponatkom.com"
    sitemap = ('<?xml version="1.0"?><sitemapindex xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
               f'<sitemap><loc>{base}/store-sitemap.xml</loc></sitemap></sitemapindex>')
    store_map = ('<?xml version="1.0"?><urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
                 f'<url><loc>{base}/store/noon/</loc></url>'
                 f'<url><loc>{base}/en/store/noon/</loc></url></urlset>')
    pages = {
        f"{base}/sitemap.xml": sitemap,
        f"{base}/store-sitemap.xml": store_map,
        f"{base}/store/noon/": _store_html(updated_days=1, tested_days=2),
        f"{base}/en/store/noon/": _store_html(updated_days=40, tested_days=50),
        base + "/": "<html><body>no codes here</body></html>",
    }
    _patch(monkeypatch, pages)

    digest = _run(session, project)
    assert digest["pages_checked"] == 2
    assert digest["codes_checked"] == 3          # YXXY1 + MCX56 + NG33 (deal skipped)
    assert digest["total_checks"] == 6           # three codes x two language pages
    assert digest["is_text"] == 6
    assert digest["link_ok"] == 6
    # Evidence is per code, not per page: a fresh cart test on the AR page
    # clears the code, and every row carries that same evidence.
    ar = [c for c in session.query(CodeCheck).all() if c.lang == "ar"]
    en = [c for c in session.query(CodeCheck).all() if c.lang == "en"]
    assert ar and en
    assert all(c.verdict == "ok" for c in ar + en)
    # NG33 carries a cart-test proof (2 days old); the other two only the page
    # date (1 day old) - both fresh, but the tiers must stay distinct.
    by_code = {}
    for c in ar + en:
        by_code.setdefault(session.get(CouponCode, c.code_id).code_norm, set()).add(
            (c.evidence_tier, c.evidence_age_days))
    assert by_code["NG33"] == {("tested", 2)}
    assert by_code["YXXY1"] == {("updated", 1)}
    # ...while the EN page's own last-updated date is still recorded as old
    en_page = session.query(CodePage).filter(CodePage.url.like("%/en/%")).one()
    assert (TODAY - en_page.page_updated_at.date()).days == 40
    types = {a.type for a in session.query(Alert).all()}
    # terms: one boilerplate drawer must raise the generic warning
    assert "code_terms_generic" in types
    code = session.query(CouponCode).filter_by(code_norm="YXXY1").one()
    assert code.expected_host == "www.noon.com"
    assert code.evidence_tier == "updated"
    assert session.query(CouponCode).filter_by(code_norm="NG33").one().evidence_tier == "tested"


def test_alerts_are_deduped_within_a_week(db, monkeypatch):
    session, project = db
    base = "https://couponatkom.com"
    pages = {
        f"{base}/sitemap.xml": ('<sitemapindex xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
                                f'<sitemap><loc>{base}/store-sitemap.xml</loc></sitemap></sitemapindex>'),
        f"{base}/store-sitemap.xml": ('<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
                                      f'<url><loc>{base}/store/noon/</loc></url></urlset>'),
        f"{base}/store/noon/": _store_html(updated_days=40, tested_days=40),
        base + "/": "<html></html>",
    }
    _patch(monkeypatch, pages)
    first = _run(session, project)
    second = _run(session, project)
    assert first["alerts_created"] > 0
    assert second["alerts_created"] == 0


def test_broken_link_and_missing_page_alerts(db, monkeypatch):
    session, project = db
    base = "https://couponatkom.com"
    pages = {
        f"{base}/sitemap.xml": ('<sitemapindex xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
                                f'<sitemap><loc>{base}/store-sitemap.xml</loc></sitemap></sitemapindex>'),
        f"{base}/store-sitemap.xml": ('<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
                                      f'<url><loc>{base}/store/noon/</loc></url>'
                                      f'<url><loc>{base}/store/gone/</loc></url></urlset>'),
        f"{base}/store/noon/": _store_html(),
        # /store/gone/ not in pages -> 404
        base + "/": "<html></html>",
    }
    links = {"https://couponatkom.com/go/3533/": {"ok": False, "status": 404,
                                                  "host": "", "verdict": "broken"}}
    _patch(monkeypatch, pages, links=links)
    digest = _run(session, project)
    assert digest["problems"] >= 1
    types = {a.type for a in session.query(Alert).all()}
    assert "code_link_broken" in types


def test_no_store_pages_fails_the_run(db, monkeypatch):
    session, project = db
    pages = {"https://couponatkom.com/sitemap.xml": "<html></html>",
             "https://couponatkom.com/store-sitemap.xml": "<html></html>"}
    _patch(monkeypatch, pages)
    with pytest.raises(RuntimeError):
        _run(session, project)


def test_watchdog_fails_a_stalled_run(db):
    session, project = db
    run = CodeCheckRun(project_id=project.id, status="running",
                       started_at=dt.datetime.utcnow() - dt.timedelta(minutes=30),
                       last_activity_at=dt.datetime.utcnow() - dt.timedelta(minutes=30))
    session.add(run)
    session.commit()
    assert weekly.fail_stalled_code_runs(session) == 1
    session.refresh(run)
    assert run.status == "failed" and run.error == "__interrupted__"


# ---------------------------------------------------------------- real routes

@pytest.fixture()
def web_env():
    """Two accounts, one project, real routes (the repo's route-test pattern)."""
    from fastapi.testclient import TestClient
    from app.db.session import get_db
    from app.main import app
    from app.web import auth

    engine = create_engine("sqlite://", connect_args={"check_same_thread": False},
                           poolclass=StaticPool)
    Base.metadata.create_all(engine)
    S = sessionmaker(bind=engine)
    s = S()
    a = User(email="owner@x.com", password_hash="x", is_active=True, email_confirmed=True)
    b = User(email="other@x.com", password_hash="x", is_active=True, email_confirmed=True)
    s.add_all([a, b])
    s.flush()
    p = Project(name="couponatkom", base_url="https://couponatkom.com", user_id=a.id)
    s.add(p)
    s.commit()

    def _db():
        d = S()
        try:
            yield d
        finally:
            d.close()
    app.dependency_overrides[get_db] = _db
    yield s, a, b, p
    app.dependency_overrides.clear()
    s.close()


def _signed(user):
    from fastapi.testclient import TestClient
    from app.main import app
    from app.web import auth
    c = TestClient(app, follow_redirects=False)
    c.cookies.set("sa_session", auth._signer().dumps({"u": user.email}))
    return c


def test_codes_page_is_owner_only(web_env):
    from fastapi.testclient import TestClient
    from app.main import app
    s, a, b, p = web_env
    assert TestClient(app, follow_redirects=False).get(
        f"/projects/{p.id}/codes").headers["location"].startswith("/login")
    assert _signed(b).get(f"/projects/{p.id}/codes").status_code == 303
    # Hidden from the product (owner decision): the owner is sent to the project.
    page = _signed(a).get(f"/projects/{p.id}/codes")
    assert page.status_code == 303 and page.headers["location"] == f"/projects/{p.id}"


def test_codes_page_renders_a_finished_run(web_env):
    s, a, b, p = web_env
    run = CodeCheckRun(project_id=p.id, status="done", pages_checked=2,
                       codes_checked=1, alerts_created=1)
    s.add(run)
    s.flush()
    page = CodePage(project_id=p.id, store_name="نون السعودية", lang="ar",
                    url="https://couponatkom.com/store/noon/", status="ok")
    s.add(page)
    s.flush()
    code = CouponCode(project_id=p.id, store_name="نون السعودية",
                      store_key="نون السعودية", code="YXXY1", code_norm="YXXY1")
    s.add(code)
    s.flush()
    s.add(CodeCheck(run_id=run.id, code_id=code.id, page_id=page.id, lang="ar",
                    page_ok=True, code_is_text=True, terms_state="generic",
                    evidence_tier="tested", evidence_age_days=2, link_ok=True,
                    link_host="www.noon.com", verdict="ok"))
    s.commit()
    # The page is hidden; the data stays and the project page has no codes card.
    r = _signed(a).get(f"/projects/{p.id}/codes")
    assert r.status_code == 303
    proj = _signed(a).get(f"/projects/{p.id}").text
    assert f"/projects/{p.id}/codes" not in proj and "YXXY1" not in proj


def test_manual_run_refuses_during_a_crawl(web_env):
    from app.db.models import CrawlRun
    s, a, b, p = web_env
    s.add(CrawlRun(project_id=p.id, status="running"))
    s.commit()
    r = _signed(a).post(f"/projects/{p.id}/codes/run")
    assert r.status_code == 303 and "notice=crawl_running" in r.headers["location"]
    assert s.query(CodeCheckRun).count() == 0

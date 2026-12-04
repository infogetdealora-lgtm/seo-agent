"""Crawler integration test with a mocked multi-page site (respx)."""
import httpx
import pytest
import respx
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.db.session import Base
from app.db.models import Project, Page, Issue
from app.core.crawler.crawl import run_crawl
from app.core.audit.runner import run_audit, diff_with_previous

BASE = "https://shop.test"

PAGE = """<html lang="ar"><head><title>{title}</title>
<meta name="description" content="{desc}">
<link rel="canonical" href="{url}">
</head><body><h1>{title}</h1><p>{body}</p>{links}</body></html>"""


def mk_page(title, desc, body, url, links):
    return PAGE.format(title=title, desc=desc, body=body, url=url, links=links)


@pytest.fixture
def db():
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine)
    s = Session()
    yield s
    s.close()


@respx.mock
def test_full_crawl_and_audit(db):
    words = "محتوى مفيد عن الكوبونات والعروض " * 20
    home = mk_page("الرئيسية", "وصف الرئيسية " * 10, words, BASE + "/",
                   '<a href="/noon">نون</a> <a href="/broken">مكسور</a> <a href="/old">قديم</a>')
    noon = mk_page("كود خصم نون", "وصف نون " * 12, words, BASE + "/noon",
                   '<a href="/">الرئيسية</a>')
    respx.get(BASE + "/robots.txt").mock(return_value=httpx.Response(
        200, text="User-agent: *\nAllow: /\nSitemap: " + BASE + "/sitemap.xml"))
    respx.get(BASE + "/sitemap.xml").mock(return_value=httpx.Response(
        200, text="""<?xml version="1.0"?>
<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
<url><loc>https://shop.test/</loc></url><url><loc>https://shop.test/noon</loc></url>
</urlset>"""))
    respx.get(BASE + "/").mock(return_value=httpx.Response(200, text=home))
    respx.get(BASE + "/noon").mock(return_value=httpx.Response(200, text=noon))
    respx.get(BASE + "/broken").mock(return_value=httpx.Response(404, text="not found"))
    respx.get(BASE + "/old").mock(return_value=httpx.Response(
        301, headers={"location": "/noon"}))

    project = Project(name="Test", base_url=BASE)
    db.add(project)
    db.commit()
    run = run_crawl(db, project, max_pages=50, rps=0, use_js=False)
    assert run.status == "done"
    assert run.pages_count >= 3

    n = run_audit(db, run, BASE)
    assert n > 0
    issues = db.query(Issue).filter_by(crawl_run_id=run.id).all()
    ids = {i.check_id for i in issues}
    assert "broken_link" in ids  # /broken 404
    urls = [(i.details or {}).get("url", "") for i in issues]
    assert any(u.endswith("/broken") for u in urls)

    # re-crawl with the broken link fixed -> diff shows it fixed
    respx.get(BASE + "/broken").mock(return_value=httpx.Response(
        200, text=mk_page("اتصلحت", "وصف كويس جداً " * 12, words, BASE + "/broken",
                          '<a href="/">الرئيسية</a>')))
    run2 = run_crawl(db, project, max_pages=50, rps=0, use_js=False)
    run_audit(db, run2, BASE)
    diff = diff_with_previous(db, run2)
    assert any("broken" in u for _c, u in diff["fixed"])


@respx.mock
def test_platform_detect():
    from app.core.crawler.detect import detect_platform
    respx.get(BASE + "/wp-json/").mock(return_value=httpx.Response(
        200, text='{"namespaces":["wp/v2"]}'))
    assert detect_platform(BASE) == "wordpress"

    respx.get("https://salla.test/wp-json/").mock(return_value=httpx.Response(404))
    respx.get("https://salla.test").mock(return_value=httpx.Response(
        200, text='<html><script src="https://cdn.salla.sa/x.js"></script></html>'))
    assert detect_platform("https://salla.test") == "salla"


def test_diff_only_comparable_pages(db):
    """Fixed counts only when the same check on the same page, crawled OK in
    both runs, is gone; dropped/failed pages are unknown, never fixed;
    near-duplicates are bucketed separately."""
    from app.db.models import Project, CrawlRun, Page, Issue
    proj = Project(name="t", base_url=BASE)
    db.add(proj); db.commit()

    def mkrun(status="done"):
        r = CrawlRun(project_id=proj.id, status=status)
        db.add(r); db.commit(); return r

    def mkpage(run, url, status):
        p = Page(crawl_run_id=run.id, url=url, status_code=status)
        db.add(p); db.commit(); return p

    def mkissue(run, page, check, url):
        i = Issue(crawl_run_id=run.id, page_id=page.id if page else None,
                  check_id=check, severity="medium", details={"url": url})
        db.add(i); db.commit(); return i

    r1 = mkrun()
    pa = mkpage(r1, BASE + "/a", 200)
    pb = mkpage(r1, BASE + "/b", 200)
    pc = mkpage(r1, BASE + "/c", 404)
    mkissue(r1, pa, "images_without_alt", BASE + "/a")   # real fix in r2
    mkissue(r1, pb, "images_without_alt", BASE + "/b")   # page drops out -> unknown
    mkissue(r1, pc, "broken_link", BASE + "/c")          # fetch fix in r2 (now 200)
    mkissue(r1, pb, "near_duplicate", BASE + "/b")       # dropped page: not counted at all
    mkissue(r1, pa, "near_duplicate", BASE + "/a")       # gone in r2: fixed_neardup

    r2 = mkrun()
    pa2 = mkpage(r2, BASE + "/a", 200)                    # 200 again, issue gone
    pc2 = mkpage(r2, BASE + "/c", 200)                    # loads now
    # /b missing from r2 sample entirely

    diff = diff_with_previous(db, r2)
    assert ("images_without_alt", BASE + "/a") in diff["fixed"]      # real fix
    assert ("broken_link", BASE + "/c") in diff["fixed"]             # page loads now
    assert all(u != BASE + "/b" for _c, u in diff["fixed"])          # dropped page: not fixed
    assert all(u != BASE + "/b" for _c, u in diff["new"])            # dropped page: not new
    assert diff["fixed_neardup"] == 1 and diff["new_neardup"] == 0   # neardup bucketed apart
    assert all(c != "near_duplicate" for c, _u in diff["new"])
    assert all(c != "near_duplicate" for c, _u in diff["fixed"])

    # a page fetched OK in r1 but failing in r2 must not count its content issues as fixed
    r3 = mkrun()
    pa3 = mkpage(r3, BASE + "/a", 200)
    pd3 = mkpage(r3, BASE + "/d", 200)
    mkissue(r3, pd3, "missing_meta_description", BASE + "/d")
    r4 = mkrun()
    mkpage(r4, BASE + "/a", 200)
    mkpage(r4, BASE + "/d", 500)  # fetch failed this run
    diff2 = diff_with_previous(db, r4)
    assert all(u != BASE + "/d" for _c, u in diff2["fixed"])         # failed fetch: unknown


def _mkrun(db, project_id, status="done"):
    from app.db.models import CrawlRun
    r = CrawlRun(project_id=project_id, status=status)
    db.add(r)
    db.flush()
    return r


def test_prune_old_runs_keeps_newest_five(db):
    from app.core.crawler.crawl import _prune_old_runs, KEEP_COMPLETED_RUNS
    p = Project(user_id=None, name="prune", base_url="https://prune.test")
    db.add(p)
    db.flush()
    for i in range(8):
        r = _mkrun(db, p.id)
        pg = Page(crawl_run_id=r.id, url=f"https://prune.test/{i}", status_code=200)
        db.add(pg)
        db.flush()
        db.add(Issue(crawl_run_id=r.id, page_id=pg.id, check_id="missing_meta_description",
                     severity="medium", details={"url": pg.url}))
    running = _mkrun(db, p.id, status="running")
    db.commit()

    deleted = _prune_old_runs(db, p.id)
    assert deleted == 8 - KEEP_COMPLETED_RUNS
    from app.db.models import CrawlRun
    remaining = db.query(CrawlRun).filter_by(project_id=p.id).order_by(CrawlRun.id).all()
    assert len(remaining) == KEEP_COMPLETED_RUNS + 1  # 5 done + the running one
    assert running in remaining
    kept_ids = {r.id for r in remaining}
    assert db.query(Page).count() == KEEP_COMPLETED_RUNS
    assert db.query(Issue).count() == KEEP_COMPLETED_RUNS
    assert all(pg.crawl_run_id in kept_ids for pg in db.query(Page).all())
    assert all(i.crawl_run_id in kept_ids for i in db.query(Issue).all())


def test_fetch_retries_429_then_succeeds():
    import respx
    from app.core.crawler import fetch as fetch_mod
    fetch_mod._penalty[0] = 1.0
    url = "https://ratelimited.test/"
    with respx.mock:
        route = respx.get(url).mock(side_effect=[
            httpx.Response(429, headers={"Retry-After": "0"}),
            httpx.Response(429),
            httpx.Response(200, text="<html>ok</html>"),
        ])
        sleeps = []
        orig_sleep = fetch_mod.time.sleep
        fetch_mod.time.sleep = lambda s: sleeps.append(s)
        try:
            with httpx.Client() as client:
                result = fetch_mod.fetch(client, url, rps=0)
        finally:
            fetch_mod.time.sleep = orig_sleep
    assert route.call_count == 3
    assert result["status"] == 200
    assert result["error"] is None
    assert len(sleeps) == 2  # one backoff sleep per 429
    assert result["redirect_chain"] == [{"url": url, "status": 200}]


def test_fetch_gives_up_on_persistent_429():
    import respx
    from app.core.crawler import fetch as fetch_mod
    fetch_mod._penalty[0] = 1.0
    url = "https://always429.test/"
    with respx.mock:
        route = respx.get(url).mock(return_value=httpx.Response(429, headers={"Retry-After": "0"}))
        orig_sleep = fetch_mod.time.sleep
        fetch_mod.time.sleep = lambda s: None
        try:
            with httpx.Client() as client:
                result = fetch_mod.fetch(client, url, rps=0)
        finally:
            fetch_mod.time.sleep = orig_sleep
    assert route.call_count == 4  # initial + 3 retries
    assert result["status"] == 429


def test_429_recorded_as_rate_limited_not_broken_link(db):
    from app.core.crawler.crawl import _record_fetch_issue
    r = _mkrun(db, 1)
    db.commit()
    _record_fetch_issue(db, r.id, "https://x.test/", {"status": 429, "error": None,
                                                      "redirect_chain": []})
    db.flush()
    issue = db.query(Issue).one()
    assert issue.check_id == "rate_limited"
    assert issue.severity == "medium"


def test_delete_project_data_removes_every_related_table(db):
    """Kareem blocker: deletion used to fail with FK violations when
    PageSpeedResult / BotVisit / Change / Alert / LlmUsage rows existed."""
    db.commit()
    from sqlalchemy import text
    db.execute(text("PRAGMA foreign_keys=ON"))  # enforce FKs like Postgres does
    from app.web.routes import _delete_project_data
    from app.db.models import (Connection, Task, Opportunity, GscQuery, Change,
                               Alert, LlmUsage, PageSpeedResult, BotVisit, CrawlRun)
    p = Project(user_id=None, name="del", base_url="https://del.test")
    db.add(p)
    db.flush()
    r = _mkrun(db, p.id)
    pg = Page(crawl_run_id=r.id, url="https://del.test/", status_code=200)
    db.add(pg)
    db.flush()
    db.add(Issue(crawl_run_id=r.id, page_id=pg.id, check_id="meta_missing",
                 severity="medium", details={"url": pg.url}))
    db.add_all([
        Connection(project_id=p.id, type="gsc"),
        Task(project_id=p.id, week="2026-W49"),
        Opportunity(project_id=p.id, type="keyword"),
        GscQuery(project_id=p.id),
        Change(project_id=p.id, entity_type="page"),
        Alert(project_id=p.id, type="drop"),
        LlmUsage(project_id=p.id, task="chat"),
        PageSpeedResult(project_id=p.id, url="https://del.test/"),
        BotVisit(project_id=p.id, bot="gptbot"),
    ])
    db.commit()
    _delete_project_data(db, p.id)
    db.delete(p)
    db.commit()  # must not raise FK violations
    for model in (Connection, Task, Opportunity, GscQuery, Change, Alert,
                  LlmUsage, PageSpeedResult, BotVisit, CrawlRun, Page, Issue,
                  Project):
        assert db.query(model).count() == 0, model.__name__


def test_beacon_js_token_guard_and_pinned_base():
    from fastapi.testclient import TestClient
    from app.main import app
    from app.config import get_settings
    get_settings.cache_clear()
    import os
    os.environ["APP_BASE_URL"] = "https://zuhoor.example"
    try:
        client = TestClient(app)
        bad = client.get("/b/not-a-token!.js")
        assert bad.status_code == 404
        good = client.get("/b/0123456789abcdef.js", headers={"host": "evil.example"})
        assert good.status_code == 200
        assert "https://zuhoor.example/b/0123456789abcdef.gif" in good.text
        assert "evil.example" not in good.text
    finally:
        del os.environ["APP_BASE_URL"]
        get_settings.cache_clear()


def test_beacon_js_fails_loud_without_app_base_url():
    import os
    from fastapi.testclient import TestClient
    from app.main import app
    from app.config import get_settings
    os.environ.pop("APP_BASE_URL", None)
    get_settings.cache_clear()
    try:
        r = TestClient(app, raise_server_exceptions=False).get("/b/0123456789abcdef.js")
        assert r.status_code == 500
    finally:
        get_settings.cache_clear()


@pytest.fixture(autouse=True)
def _allow_test_hosts(monkeypatch):
    # respx-mocked hosts (shop.test) do not resolve publicly; the SSRF guard
    # is covered separately in tests/test_netguard.py.
    import app.core.netguard as ng
    monkeypatch.setattr(ng, "safe_url", lambda u: True)

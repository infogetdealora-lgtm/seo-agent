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

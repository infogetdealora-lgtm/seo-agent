from app.core.crawler.robots import parse_robots, sitemaps_from_robots
from app.core.crawler.sitemap import parse_sitemap

ROBOTS = """User-agent: *
Disallow: /admin
Sitemap: https://example.com/wp-sitemap.xml
"""

SITEMAP = """<?xml version="1.0" encoding="UTF-8"?>
<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
<url><loc>https://example.com/</loc></url>
<url><loc>https://example.com/noon</loc></url>
</urlset>"""

INDEX = """<?xml version="1.0" encoding="UTF-8"?>
<sitemapindex xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
<sitemap><loc>https://example.com/posts.xml</loc></sitemap>
</sitemapindex>"""


def test_robots():
    rp = parse_robots(ROBOTS, "https://example.com")
    assert not rp.can_fetch("SEOAgentBot/0.1", "https://example.com/admin/x")
    assert rp.can_fetch("SEOAgentBot/0.1", "https://example.com/noon")
    assert sitemaps_from_robots(ROBOTS, "https://example.com") == [
        "https://example.com/wp-sitemap.xml"]


def test_sitemap_urlset():
    pages, children = parse_sitemap(SITEMAP)
    assert pages == ["https://example.com/", "https://example.com/noon"]
    assert children == []


def test_sitemap_index():
    pages, children = parse_sitemap(INDEX)
    assert pages == []
    assert children == ["https://example.com/posts.xml"]


def test_redirect_chain_capture():
    import httpx, respx
    from app.core.crawler.fetch import fetch
    with respx.mock:
        respx.get("https://r.test/a").mock(return_value=httpx.Response(
            301, headers={"location": "/b"}))
        respx.get("https://r.test/b").mock(return_value=httpx.Response(
            301, headers={"location": "/c"}))
        respx.get("https://r.test/c").mock(return_value=httpx.Response(
            200, text="<html>done</html>"))
        with httpx.Client(timeout=10) as c:
            out = fetch(c, "https://r.test/a", rps=0)
    assert out["final_url"] == "https://r.test/c"
    assert len(out["redirect_chain"]) == 3


import pytest as _pytest


@_pytest.fixture(autouse=True)
def _allow_test_hosts(monkeypatch):
    # httpx MockTransport hosts (example.com redirects) must pass; the SSRF
    # guard itself is covered in tests/test_netguard.py.
    import app.core.netguard as ng
    monkeypatch.setattr(ng, "safe_url", lambda u: True)

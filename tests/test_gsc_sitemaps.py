"""Item 11 -> the two Search Console writes the auto-fixer needs.

Only sitemaps are writable through the Search Console API, so these two calls
are the whole auto-fix surface. Both must fail loudly: a read-only grant that
silently looked like "no sitemaps" would send the fixer off submitting a
sitemap that already exists.
"""
import httpx
import pytest

from app.core.gsc import google as g

TOKEN = "ya29.example"
SITE = "https://shop.test/"


def test_list_sitemaps_returns_what_search_console_holds(monkeypatch):
    seen = {}

    def fake_get(url, headers=None, timeout=None):
        seen["url"] = url
        seen["auth"] = headers["Authorization"]
        return httpx.Response(200, json={"sitemap": [
            {"path": "https://shop.test/sitemap.xml", "isPending": False,
             "lastSubmitted": "2026-12-01T10:00:00.000Z"}]},
            request=httpx.Request("GET", url))

    monkeypatch.setattr(g.httpx, "get", fake_get)
    rows = g.list_sitemaps(TOKEN, SITE)
    assert [r["path"] for r in rows] == ["https://shop.test/sitemap.xml"]
    assert seen["auth"] == f"Bearer {TOKEN}"
    # the property is URL-encoded into the path, slashes and all
    assert "sites/https%3A%2F%2Fshop.test%2F/sitemaps" in seen["url"]


def test_list_sitemaps_raises_on_a_read_only_grant(monkeypatch):
    def fake_get(url, headers=None, timeout=None):
        return httpx.Response(403, json={"error": {"code": 403}},
                              request=httpx.Request("GET", url))

    monkeypatch.setattr(g.httpx, "get", fake_get)
    with pytest.raises(httpx.HTTPStatusError):
        g.list_sitemaps(TOKEN, SITE)


def test_submit_sitemap_puts_the_sitemap_and_reports_the_status(monkeypatch):
    seen = {}

    def fake_put(url, headers=None, timeout=None):
        seen["url"] = url
        return httpx.Response(204, request=httpx.Request("PUT", url))

    monkeypatch.setattr(g.httpx, "put", fake_put)
    assert g.submit_sitemap(TOKEN, SITE, "https://shop.test/sitemap.xml") == {"ok": True, "status": 204}
    assert seen["url"].endswith("/sitemaps/https%3A%2F%2Fshop.test%2Fsitemap.xml")


def test_submit_sitemap_raises_when_google_refuses(monkeypatch):
    def fake_put(url, headers=None, timeout=None):
        return httpx.Response(403, json={"error": {"code": 403}},
                              request=httpx.Request("PUT", url))

    monkeypatch.setattr(g.httpx, "put", fake_put)
    with pytest.raises(httpx.HTTPStatusError):
        g.submit_sitemap(TOKEN, SITE, "https://shop.test/sitemap.xml")

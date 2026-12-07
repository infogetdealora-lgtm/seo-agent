"""Item 11 -> collecting the facts the panel shows.

Each collector must report what it actually saw. A site that cannot be reached,
a robots.txt that answers 404 and a sitemap list the grant cannot read all have
to end up as "could not judge", never as a passing fact.
"""
import os

os.environ.setdefault("ENCRYPTION_KEY", "3rZ8kM0aWQ2yTn5vBc1xLp7dHs4jFg6uKe9oRi2tYq8=")

import httpx  # noqa: E402

from app.core.gsc import health  # noqa: E402

PROP = "https://shop.test/"


def _client(routes: dict) -> httpx.Client:
    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        for key, resp in routes.items():
            if url.startswith(key):
                return resp(request)
        return httpx.Response(404, request=request)

    return httpx.Client(transport=httpx.MockTransport(handler), follow_redirects=True)


def test_probe_follows_http_to_https_and_www_to_the_apex():
    routes = {
        "https://shop.test/": lambda r: httpx.Response(200, request=r),
        "http://shop.test/": lambda r: httpx.Response(301, headers={"Location": "https://shop.test/"}, request=r),
        "https://www.shop.test/": lambda r: httpx.Response(301, headers={"Location": "https://shop.test/"}, request=r),
    }
    got = health.probe_schemes(PROP, client=_client(routes))
    assert got["https"]["status"] == 200
    assert got["http"]["redirects_to_https"] is True
    assert got["www"]["same_host_after_redirect"] is True


def test_probe_reports_an_unreachable_scheme_as_none():
    def boom(request):
        raise httpx.ConnectError("refused")

    got = health.probe_schemes(PROP, client=_client({"http://shop.test/": boom}))
    assert got["http"]["status"] is None
    assert got["https"]["status"] == 404      # the default route answered


def test_robots_reads_the_sitemap_lines_and_ignores_comments():
    body = "# hello\nUser-agent: *\nDisallow: /admin\nSitemap: https://shop.test/sitemap.xml\n"
    got = health.read_robots(PROP, client=_client({
        "https://shop.test/robots.txt": lambda r: httpx.Response(200, text=body, request=r)}))
    assert got == {"status": 200, "blocks_all": False,
                   "sitemaps": ["https://shop.test/sitemap.xml"]}


def test_robots_flags_a_blanket_disallow():
    got = health.read_robots(PROP, client=_client({
        "https://shop.test/robots.txt": lambda r: httpx.Response(200, text="User-agent: *\nDisallow: /\n", request=r)}))
    assert got["blocks_all"] is True


def test_a_missing_robots_file_is_a_404_not_a_crash():
    got = health.read_robots(PROP, client=_client({}))
    assert got["status"] == 404 and got["sitemaps"] == []


class FakeConn:
    def __init__(self, property_url=PROP, scopes="openid email", sync_attempted_at=None,
                 sync_rows=0, encrypted_credentials=None):
        self.encrypted_credentials = encrypted_credentials
        self.sync_attempted_at = sync_attempted_at
        self.sync_rows = sync_rows
        self.property_url = property_url
        self.scopes = scopes


def _conn(**kw):
    import json
    from app.core.crypto import encrypt_secret
    conn = FakeConn(**kw)
    conn.encrypted_credentials = encrypt_secret(json.dumps(
        {"property": conn.property_url, "scopes": conn.scopes, "refresh_token": "r"}))
    return conn


def test_collect_reports_all_seven_checks_and_never_invents_a_sitemap_list():
    routes = {
        "https://shop.test/": lambda r: httpx.Response(200, request=r),
        "http://shop.test/": lambda r: httpx.Response(301, headers={"Location": "https://shop.test/"}, request=r),
        "https://www.shop.test/": lambda r: httpx.Response(301, headers={"Location": "https://shop.test/"}, request=r),
        "https://shop.test/robots.txt": lambda r: httpx.Response(
            200, text="Sitemap: https://shop.test/sitemap.xml\n", request=r),
    }
    got = health.collect(_conn(), access_token=None, client=_client(routes))
    keys = [c["key"] for c in got["checks"]]
    assert keys == ["ownership", "coverage", "verification", "sitemap", "robots",
                    "permission", "sync"]
    # no access token means the sitemap list could not be read: the check says so
    sitemap = next(c for c in got["checks"] if c["key"] == "sitemap")
    assert sitemap["status"] == "warn" and sitemap["facts"]["reason"] == "not_read"
    assert got["summary"]["total"] == 7

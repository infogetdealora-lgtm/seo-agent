"""The two sitemap findings the crawl records (R13, R62, R95, R272).

Both used to be created inline in the crawl loop, so nothing but a live crawl
could reach them and neither had a test. The decision now lives in two
functions and these tests hold them to the rules.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.core.crawler.crawl import sitemap_missing_issue, sitemap_read  # noqa: E402

BASE = "https://example.com"
SITEMAP = BASE + "/sitemap.xml"
CHILD = BASE + "/sitemap-pages.xml"

URLSET = """<?xml version="1.0" encoding="UTF-8"?>
<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
  <url><loc>https://example.com/a</loc></url>
  <url><loc>https://example.com/b</loc></url>
  <url><loc>https://other.test/x</loc></url>
</urlset>"""

INDEX = """<?xml version="1.0" encoding="UTF-8"?>
<sitemapindex xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
  <sitemap><loc>https://example.com/sitemap-pages.xml</loc></sitemap>
</sitemapindex>"""


def res(status, html=""):
    return {"status": status, "html": html, "error": ""}


def test_a_declared_sitemap_that_does_not_answer_200_is_a_problem():
    urls, children, seen, issues = sitemap_read([SITEMAP], {SITEMAP: res(500)}, BASE)
    assert urls == set() and children == [] and seen is False
    assert [i["check_id"] for i in issues] == ["sitemap_problem"]
    assert issues[0]["severity"] == "medium"
    assert issues[0]["details"] == {"sitemap": SITEMAP, "status": 500}


def test_a_404_on_the_declared_sitemap_is_reported_with_its_status():
    _u, _c, _s, issues = sitemap_read([SITEMAP], {SITEMAP: res(404)}, BASE)
    assert issues[0]["details"]["status"] == 404


def test_a_working_sitemap_yields_same_host_pages_only():
    urls, children, seen, issues = sitemap_read([SITEMAP], {SITEMAP: res(200, URLSET)}, BASE)
    assert urls == {BASE + "/a", BASE + "/b"}   # other.test is not this site
    assert children == [] and seen is True and issues == []


def test_an_index_gives_child_sitemaps_not_pages():
    urls, children, seen, issues = sitemap_read([SITEMAP], {SITEMAP: res(200, INDEX)}, BASE)
    assert urls == set() and children == [CHILD]
    assert seen is False and issues == []       # the child has not been read yet


def test_a_child_sitemap_supplies_the_pages():
    urls, _c, seen, _i = sitemap_read([CHILD], {CHILD: res(200, URLSET)}, BASE)
    assert urls == {BASE + "/a", BASE + "/b"} and seen is True


def test_sitemap_missing_only_when_nothing_parsed():
    assert sitemap_missing_issue(True, [SITEMAP]) is None
    miss = sitemap_missing_issue(False, [SITEMAP])
    assert miss["check_id"] == "sitemap_missing"
    assert miss["severity"] == "medium"
    assert miss["details"] == {"tried": [SITEMAP]}
    assert sitemap_missing_issue(False, [])["details"] == {"tried": []}


def test_a_site_whose_only_sitemap_is_broken_reports_both_findings():
    """Both are true and both are worth saying: the file the site declared does
    not work, and no map of the site was found."""
    _u, _c, seen, issues = sitemap_read([SITEMAP], {SITEMAP: res(503)}, BASE)
    assert [i["check_id"] for i in issues] == ["sitemap_problem"]
    assert sitemap_missing_issue(seen, [SITEMAP])["check_id"] == "sitemap_missing"

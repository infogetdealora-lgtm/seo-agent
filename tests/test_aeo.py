"""Tests for the AEO/GEO readiness engine. No network: every fetch is fake."""
from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.core.geo import aeo_score, crawlers  # noqa: E402

HTML = """<!doctype html><html lang="ar"><head>
<title>كوبونات السعودية 2026 — أكواد خصم متاجر</title>
<meta name="description" content="أكواد خصم محدثة يوميًا لأشهر متاجر السعودية والإمارات، مع تأكيد كل كود قبل النشر.">
<link rel="canonical" href="https://example.com/">
<script type="application/ld+json">
{"@context":"https://schema.org","@graph":[
 {"@type":"Organization","name":"Example","sameAs":["https://x.com/example"]},
 {"@type":"WebSite","url":"https://example.com"},
 {"@type":"BreadcrumbList","itemListElement":[]},
 {"@type":"FAQPage","mainEntity":[],"dateModified":"2026-12-01"}
]}
</script></head><body>
<h1>كوبونات خصم السعودية</h1>
<h2>إزاي أستخدم الكود؟</h2>
<p>الكود بيتنسخ من صفحة المتجر ويتربط عند الدفع، ولو مش مقبول بنستبدله خلال يوم عمل واحد، وكل كود بنختبره قبل النشر وبنكتب تاريخ الاختبار على كارت العرض عشان تعرف إنه شغال النهارده.</p>
<p>""" + ("كلام توضيحي عن المتاجر والأكواد وطريقة التأكد. " * 60) + """</p>
<a href="/store/noon">نون</a><a href="/store/amazon">أمازون</a>
<a href="/store/ikea">ايكيا</a><a href="/store/namshi">نمشي</a>
<a href="/store/level">ليفل</a><a href="/store/fnp">FNP</a>
<a href="/store/aya">آية</a><a href="/store/reef">ريف</a>
<a href="/store/voga">فوجا</a><a href="/store/nice">نايس</a>
<a href="https://www.sama.gov.sa/">مصدر</a>
<img src="a.png" alt="كود خصم نون"><img src="b.png" alt="">
</body></html>"""

ROBOTS_BLOCKED = """
User-agent: *
Disallow: /wp-admin/
Allow: /wp-admin/admin-ajax.php

User-agent: GPTBot
Disallow: /

User-agent: ClaudeBot
Disallow: /
Sitemap: https://example.com/sitemap.xml
"""


def _fetcher(routes):
    def fetch(url, timeout=15.0):
        key = url.replace("https://example.com", "") or "/"
        if key in routes:
            status, body = routes[key]
            return {"status": status, "url": url, "headers": {},
                    "text": body, "error": ""}
        return {"status": 404, "url": url, "headers": {}, "text": "", "error": ""}
    return fetch


def test_robots_longest_match_and_wildcards():
    groups = crawlers.parse_robots(ROBOTS_BLOCKED)
    own, explicit = crawlers.rules_for(groups, "GPTBot")
    assert explicit and not crawlers.is_allowed(own, "/")
    star, explicit_star = crawlers.rules_for(groups, "PerplexityBot")
    assert not explicit_star
    assert crawlers.is_allowed(star, "/store/noon")
    assert not crawlers.is_allowed(star, "/wp-admin/x")
    assert crawlers.is_allowed(star, "/wp-admin/admin-ajax.php")
    rules = crawlers.parse_robots("User-agent: *\nDisallow: /*.pdf$\n")
    r, _explicit = crawlers.rules_for(rules, "AnyBot")
    assert not crawlers.is_allowed(r, "/catalog.pdf")
    assert crawlers.is_allowed(r, "/catalog.pdf.html")


def test_bot_access_states():
    bots = crawlers.bot_access(ROBOTS_BLOCKED, ["/", "/store/noon"])
    by = {b["agent"]: b for b in bots}
    assert by["GPTBot"]["state"] == "blocked"
    assert by["PerplexityBot"]["state"] == "allowed"
    assert by["GPTBot"]["kind"] == "training"


def test_blanket_block_detected():
    assert crawlers._blanket_block("User-agent: *\nDisallow: /\n")
    assert not crawlers._blanket_block(ROBOTS_BLOCKED)


def test_full_score_on_good_site():
    fetch = _fetcher({
        "/": (200, HTML),
        "/robots.txt": (200, "User-agent: *\nDisallow: /wp-admin/\n"
                              "Sitemap: https://example.com/sitemap.xml\n"),
        "/llms.txt": (200, "# Example\n\n> أكواد خصم محدثة.\n\n## صفحات\n"
                           + "".join(f"- [صفحة {i}](https://example.com/p{i})\n" for i in range(6))),
        "/sitemap.xml": (200, "<urlset></urlset>"),
    })
    access = crawlers.audit_access("https://example.com", fetch=fetch)
    page = aeo_score.extract(HTML)
    result = aeo_score.score(access, page)
    assert access["llms"]["present"]
    assert result["score"] >= 80, result
    assert not [i for i in result["issues"] if i["severity"] == "high"], result["issues"]


def test_blocked_bots_and_missing_llms_cost_points():
    fetch = _fetcher({
        "/": (200, HTML),
        "/robots.txt": (200, ROBOTS_BLOCKED),
        "/sitemap.xml": (200, "<urlset></urlset>"),
    })
    access = crawlers.audit_access("https://example.com", fetch=fetch)
    result = aeo_score.score(access, aeo_score.extract(HTML))
    cats = {c["key"]: c["score"] for c in result["categories"]}
    assert cats["access"] < 100
    assert cats["llms"] == 0
    assert any(i["check_id"] == "aeo_bots_blocked" for i in result["issues"])
    assert any(i["check_id"] == "aeo_llms_missing" for i in result["issues"])


def test_blank_page_scores_low():
    fetch = _fetcher({"/": (200, "<html><body><p>hi</p></body></html>"),
                      "/robots.txt": (404, "")})
    access = crawlers.audit_access("https://example.com", fetch=fetch)
    result = aeo_score.score(access, aeo_score.extract("<html><body><p>hi</p></body></html>"))
    assert result["score"] < 40
    assert any(i["check_id"] == "aeo_no_h1" for i in result["issues"])


def test_oversized_llms_flagged():
    big = "# Big\n\n> وصف\n\n" + "".join(
        f"- [p{i}](https://example.com/{i})\n" for i in range(3000))
    fetch = _fetcher({"/": (200, HTML),
                      "/robots.txt": (200, "Sitemap: https://example.com/sitemap.xml\n"),
                      "/llms.txt": (200, big)})
    access = crawlers.audit_access("https://example.com", fetch=fetch)
    result = aeo_score.score(access, aeo_score.extract(HTML))
    assert any(i["check_id"] == "aeo_llms_too_big" for i in result["issues"])


def test_parser_survives_broken_html():
    page = aeo_score.extract("<html><h1>عنوان<p>نص<script type='application/ld+json'>{bad json}")
    assert page["h1"] == ["عنوان"]
    assert page["jsonld_blocks"] == 1
    assert page["types"] == []


GOOGLEBOT_BLOCKED = """
User-agent: *
Allow: /

User-agent: Googlebot
Disallow: /
Sitemap: https://example.com/sitemap.xml
"""


def test_googlebot_blocked_zeroes_access_and_says_why():
    fetch = _fetcher({"/": (200, HTML), "/robots.txt": (200, GOOGLEBOT_BLOCKED),
                      "/sitemap.xml": (200, "<urlset></urlset>")})
    access = crawlers.audit_access("https://example.com", fetch=fetch)
    by = {b["agent"]: b for b in access["bots"]}
    assert by["Googlebot"]["kind"] == "search"
    assert by["Googlebot"]["state"] == "blocked"
    result = aeo_score.score(access, aeo_score.extract(HTML))
    cats = {c["key"]: c["score"] for c in result["categories"]}
    assert cats["access"] == 0
    assert any(i["check_id"] == "aeo_googlebot_blocked" for i in result["issues"])


def test_googlebot_allowed_adds_no_issue():
    fetch = _fetcher({"/": (200, HTML),
                      "/robots.txt": (200, "User-agent: *\nAllow: /\n"
                                            "Sitemap: https://example.com/sitemap.xml\n"),
                      "/sitemap.xml": (200, "<urlset></urlset>")})
    access = crawlers.audit_access("https://example.com", fetch=fetch)
    result = aeo_score.score(access, aeo_score.extract(HTML))
    assert not any(i["check_id"].startswith("aeo_googlebot") for i in result["issues"])


def test_llms_txt_is_a_small_experimental_slice():
    assert sum(w for _k, w in aeo_score.WEIGHTS) == 100
    weights = dict(aeo_score.WEIGHTS)
    assert weights["llms"] <= 5
    assert "llms" in aeo_score.EXPERIMENTAL
    fetch = _fetcher({"/": (200, HTML),
                      "/robots.txt": (200, "Sitemap: https://example.com/sitemap.xml\n"),
                      "/sitemap.xml": (200, "<urlset></urlset>")})
    access = crawlers.audit_access("https://example.com", fetch=fetch)
    result = aeo_score.score(access, aeo_score.extract(HTML))
    cats = {c["key"]: c for c in result["categories"]}
    assert cats["llms"]["experimental"] is True
    assert cats["llms"]["weight"] == 5


def test_llms_presence_moves_the_total_by_at_most_its_weight():
    base = {"/": (200, HTML),
            "/robots.txt": (200, "Sitemap: https://example.com/sitemap.xml\n"),
            "/sitemap.xml": (200, "<urlset></urlset>")}
    without = aeo_score.score(
        crawlers.audit_access("https://example.com", fetch=_fetcher(base)),
        aeo_score.extract(HTML))["score"]
    with_llms = aeo_score.score(
        crawlers.audit_access("https://example.com", fetch=_fetcher(dict(
            base, **{"/llms.txt": (200, "# Example\n\n> وصف.\n\n## صفحات\n" + "".join(
                f"- [ص{i}](https://example.com/p{i})\n" for i in range(6)))}))),
        aeo_score.extract(HTML))["score"]
    assert 0 <= with_llms - without <= 5


def _cats(access, html=HTML):
    page = aeo_score.extract(html)
    return {c["key"]: c["score"] for c in aeo_score.score(access, page)["categories"]}


def test_llms_category_ladder_is_exact():
    """R34/R36 -> aeo_score.llms: 60 for the file, +10 H1, +10 summary, +20 for
    five links (+10 for one). The slice is 5% of the total, so the ladder has
    to be exact or the score moves by numbers nobody can trace."""
    def access(**llms):
        return {"bots": [], "host": "example.com",
                "robots": {"sitemaps": [], "blanket_block": False},
                "home": {"status": 200}, "llms": llms}

    assert _cats(access(present=True))["llms"] == 60
    assert _cats(access(present=True, h1="X"))["llms"] == 70
    assert _cats(access(present=True, h1="X", summary="s"))["llms"] == 80
    assert _cats(access(present=True, h1="X", summary="s", links=1))["llms"] == 90
    assert _cats(access(present=True, h1="X", summary="s", links=5))["llms"] == 100
    assert _cats(access(present=False))["llms"] == 0


TRUST_HTML = """<!doctype html><html lang="ar"><head>
<title>اتصل بنا — متجر كوبونات</title>
<script type="application/ld+json">
{"@context":"https://schema.org","@type":"Organization","name":"Example",
 "sameAs":["https://x.com/example"],"dateModified":"2026-12-01"}
</script></head><body><h1>تواصل معنا</h1>
""" + "".join(f'<a href="/p{i}">صفحة {i}</a>' for i in range(10)) + """
<a href="https://www.sama.gov.sa/">مصدر خارجي</a></body></html>"""


def test_trust_category_components_add_up_to_one_hundred():
    """R22 -> aeo_score.trust: sameAs 25, dates 20, an external source 20, a
    contact/about signal 15, ten internal links 20. Each one is a number with a
    source, and the five together are the whole category."""
    access = {"bots": [], "host": "example.com",
              "robots": {"sitemaps": [], "blanket_block": False},
              "home": {"status": 200}, "llms": {"present": False}}
    assert _cats(access, TRUST_HTML)["trust"] == 100
    bare = ("<html lang='ar'><head><title>متجر</title></head>"
            "<body><h1>متجر</h1></body></html>")
    assert _cats(access, bare)["trust"] == 0


def test_access_probe_reads_robots_and_names_every_bot_it_checked():
    """R03/R35/R52/R53 -> geo.crawlers: the reach probe behind the access
    score. It must report the sitemaps robots declares and a state per bot."""
    fetch = _fetcher({"/": (200, HTML), "/robots.txt": (200, ROBOTS_BLOCKED),
                      "/sitemap.xml": (200, "<urlset></urlset>")})
    access = crawlers.audit_access("https://example.com", fetch=fetch)
    assert access["robots"]["sitemaps"] == ["https://example.com/sitemap.xml"]
    assert access["paths_checked"] == ["/"]
    states = {b["agent"]: b["state"] for b in access["bots"]}
    assert states["GPTBot"] == "blocked" and states["Googlebot"] == "allowed"


def test_llms_probe_reads_h1_summary_and_links():
    """R34/R36 -> geo.llms_txt: the live probe the llms category is scored
    from. A file that is not there is absent, not empty-but-present."""
    body = ("# Example\n\n> أكواد خصم محدثة يوميًا.\n\n## صفحات\n"
            + "".join(f"- [صفحة {i}](https://example.com/p{i})\n" for i in range(6)))
    got = crawlers.audit_llms("https://example.com", fetch=_fetcher({"/llms.txt": (200, body)}))
    assert got["present"] is True
    assert got["h1"] == "Example" and got["summary"] == "أكواد خصم محدثة يوميًا."
    assert got["links"] == 6 and got["sections"] == 1
    miss = crawlers.audit_llms("https://example.com", fetch=_fetcher({}))
    assert miss["present"] is False and miss["links"] == 0 and miss["status"] == 404

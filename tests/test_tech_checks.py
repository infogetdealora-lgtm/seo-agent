"""The technical rules that had no check (item 3, 2026-12-06).

R63 crawl budget spent on parameter URLs, R131 meta tags Google ignores, R132
robots vs googlebot. Each check is tested on the measurement, not on the text.
"""
from types import SimpleNamespace as NS

from app.core.audit.base import Ctx, REGISTRY
from app.core.audit import checks  # noqa: F401  (registers)
from app.core.crawler.extract import extract_page

BASE = "https://example.com"


def page(id=1, url=BASE + "/", **kw):
    base = dict(id=id, url=url, final_url=url, status_code=200, title="عنوان",
                meta_description="وصف", h1="h", h1_count=1, canonical=url,
                robots_meta="index", word_count=300, lang="ar", load_ms=100,
                schema_json={}, internal_links=[], images_without_alt=0,
                content_hash=f"h{id}", shingles=[], from_sitemap=False,
                redirect_chain=[], js_rendered=False, extras={})
    base.update(kw)
    return NS(**base)


def ctx(pages):
    return Ctx(pages=[p for p in pages if p.status_code == 200], all_pages=pages,
               base_url=BASE, settings=None)


def run(cid, c):
    return REGISTRY[cid].issues(c)


def test_param_urls_names_the_parameter_not_every_url():
    """R63: one finding per parameter name, with the count of URLs behind it."""
    pages = [
        page(1, url=BASE + "/?utm_source=newsletter"),
        page(2, url=BASE + "/store?sort=price"),
        page(3, url=BASE + "/store?sort=name"),
        page(4, url=BASE + "/clean"),
    ]
    out = run("param_urls", ctx(pages))
    by = {i["details"]["param"]: i["details"] for i in out}
    assert set(by) == {"utm_source", "sort"}
    assert by["sort"]["urls"] == 2
    assert by["sort"]["example"] == BASE + "/store?sort=price"
    assert all(i["severity"] == "medium" for i in out)


def test_param_urls_sees_the_repeated_parameter_and_session_ids():
    pages = [page(1, url=BASE + "/a?p=1&p=2"),
             page(2, url=BASE + "/b?PHPSESSID=abc")]
    params = {i["details"]["param"] for i in run("param_urls", ctx(pages))}
    assert params == {"p", "phpsessid"}


def test_param_urls_reads_internal_links_too():
    pages = [page(1, internal_links=[BASE + "/x?gclid=1", BASE + "/y"])]
    out = run("param_urls", ctx(pages))
    assert [i["details"]["param"] for i in out] == ["gclid"]


def test_clean_urls_raise_nothing():
    pages = [page(1), page(2, url=BASE + "/store/noon"), page(3, url=BASE + "/p/2")]
    assert run("param_urls", ctx(pages)) == []


def test_extract_keeps_the_meta_tags_the_page_declares():
    html = ('<html><head><title>t</title>'
            '<meta name="keywords" content="كوبون, خصم">'
            '<meta name="googlebot" content="noindex">'
            '<meta property="og:title" content="t"></head>'
            '<body><h1>h</h1><p>نص</p></body></html>')
    got = extract_page(html, BASE + "/", BASE)
    assert got["extras"]["meta"]["keywords"] == "كوبون, خصم"
    assert got["extras"]["meta"]["googlebot"] == "noindex"
    assert got["extras"]["meta"]["og:title"] == "t"


def test_meta_unsupported_flags_only_the_ignored_names():
    """R131: keywords is the classic one. A supported tag is never flagged."""
    bad = page(1, extras={"meta": {"keywords": "a, b", "revisit-after": "7 days",
                                   "description": "d"}})
    good = page(2, url=BASE + "/ok", extras={"meta": {"description": "d",
                                                      "viewport": "width=device-width"}})
    out = run("meta_unsupported", ctx([bad, good]))
    assert len(out) == 1 and out[0]["page_id"] == 1
    assert out[0]["details"]["tags"] == ["keywords", "revisit-after"]
    assert out[0]["severity"] == "low"


def test_robots_and_googlebot_disagreeing_is_a_finding():
    """R132: robots=index with googlebot=noindex leaves Google out of the page
    while the owner thinks it is indexed."""
    conflict = page(1, robots_meta="index",
                    extras={"meta": {"robots": "index", "googlebot": "noindex"}})
    out = run("robots_meta_conflict", ctx([conflict]))
    assert len(out) == 1
    assert out[0]["details"]["google_follows"] == "noindex"
    assert out[0]["severity"] == "medium"


def test_agreeing_tags_and_a_single_tag_raise_nothing():
    agree = page(1, robots_meta="noindex",
                 extras={"meta": {"robots": "noindex", "googlebot": "noindex"}})
    single = page(2, url=BASE + "/b", robots_meta="index",
                  extras={"meta": {"robots": "index"}})
    assert run("robots_meta_conflict", ctx([agree, single])) == []

"""Trust checks: About, Contact, byline, dates, and the cannot-tell cases."""
import os
import sys
from types import SimpleNamespace

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from selectolax.lexbor import LexborHTMLParser as HTMLParser  # noqa: E402

from app.core.audit.base import Ctx  # noqa: E402
from app.core.audit.checks import trust  # noqa: E402
from app.core.crawler.extract import _trust_signals  # noqa: E402
from app.core.reports.categories import CATEGORY_OF, CONTENT  # noqa: E402

BASE = "https://example.com"


def page(path, *, words=200, links=None, trust_signals=None, schema_types=None,
         article_meta=False, headings=None, date_published=None,
         date_modified=None, status=200, pid=None):
    extras = {"trust": trust_signals or {},
              "vis": {"schema_types": schema_types or [],
                      "has_article_meta": article_meta},
              "headings": headings or [],
              "date_published": date_published,
              "date_modified": date_modified}
    return SimpleNamespace(id=pid if pid is not None else abs(hash(path)) % 10_000,
                           url=BASE + path, status_code=status, word_count=words,
                           internal_links=links or [], extras=extras)


def ctx(pages):
    return Ctx(pages=pages, all_pages=pages, base_url=BASE, settings=None)


def ids(issues):
    return sorted(i["check_id"] for i in issues)


def test_a_complete_site_raises_nothing():
    home = page("/", links=[BASE + "/about", BASE + "/contact"])
    about = page("/about", trust_signals={"about_href": BASE + "/about"})
    contact = page("/contact", trust_signals={"contact_methods": ["mailto"]})
    article = page("/blog/post", words=900, schema_types=["Article"],
                   headings=["h2 a", "h2 b"],
                   trust_signals={"author": "Ahmed Eid"},
                   date_published="2026-01-01")
    assert ids(trust.run(ctx([home, about, contact, article]))) == []


def test_about_missing_on_a_real_crawl():
    home = page("/", links=[])
    others = [page(f"/p{i}") for i in range(6)]
    assert "trust_about_missing" in ids(trust.run(ctx([home] + others)))


def test_about_is_unknown_not_missing_on_a_tiny_crawl():
    home = page("/", links=[])
    issues = ids(trust.run(ctx([home, page("/p1")])))
    assert "trust_about_unknown" in issues
    assert "trust_about_missing" not in issues
    assert "trust_contact_unknown" in issues
    assert "trust_contact_missing" not in issues


def test_about_page_that_nothing_links_to():
    home = page("/", links=[BASE + "/contact"])
    about = page("/about")
    contact = page("/contact", trust_signals={"contact_methods": ["tel"]})
    assert "trust_about_unlinked" in ids(trust.run(ctx([home, about, contact])))


def test_contact_page_without_any_way_to_get_in_touch():
    home = page("/", links=[BASE + "/about", BASE + "/contact"])
    about = page("/about")
    contact = page("/contact", trust_signals={"contact_methods": []})
    issues = ids(trust.run(ctx([home, about, contact])))
    assert "trust_contact_no_method" in issues
    assert "trust_contact_missing" not in issues


def test_article_without_author_or_date_is_flagged():
    home = page("/", links=[BASE + "/about", BASE + "/contact"])
    about = page("/about")
    contact = page("/contact", trust_signals={"contact_methods": ["form"]})
    article = page("/blog/post", words=900, schema_types=["BlogPosting"],
                   headings=["h2 a"], trust_signals={})
    issues = ids(trust.run(ctx([home, about, contact, article])))
    assert "trust_author_missing" in issues
    assert "trust_date_missing" in issues


def test_a_short_page_is_not_treated_as_an_article():
    # 120 words, no article markup: a byline is not expected here, so the
    # absence of one is not a finding.
    home = page("/", links=[BASE + "/about", BASE + "/contact"])
    about = page("/about")
    contact = page("/contact", trust_signals={"contact_methods": ["mailto"]})
    short = page("/services", words=120)
    issues = ids(trust.run(ctx([home, about, contact, short])))
    assert "trust_author_missing" not in issues
    assert "trust_date_missing" not in issues


def test_no_article_pages_means_cannot_tell_not_missing():
    home = page("/", links=[BASE + "/about", BASE + "/contact"])
    about = page("/about")
    contact = page("/contact", trust_signals={"contact_methods": ["mailto"]})
    issues = ids(trust.run(ctx([home, about, contact])))
    assert "trust_author_unknown" in issues
    assert "trust_date_unknown" in issues
    assert "trust_author_missing" not in issues


def test_an_empty_crawl_produces_nothing():
    assert trust.run(ctx([])) == []


def test_every_trust_check_has_a_report_category():
    for check_id in ("trust_about_missing", "trust_about_unlinked",
                     "trust_about_unknown", "trust_contact_missing",
                     "trust_contact_no_method", "trust_contact_unknown",
                     "trust_author_missing", "trust_author_unknown",
                     "trust_date_missing", "trust_date_unknown"):
        assert CATEGORY_OF.get(check_id) == CONTENT, check_id


def test_trust_signals_read_links_methods_and_author():
    html = """<html><body>
      <a href="/about-us">About</a>
      <a href="/contact">Contact</a>
      <a href="mailto:hi@example.com">Mail</a>
      <a href="tel:+201000000000">Call</a>
      <form action="/contact/send"><input type="email" name="e"></form>
      <script type="application/ld+json">
        {"@type": "Article", "author": {"@type": "Person", "name": "Ahmed Eid"}}
      </script>
    </body></html>"""
    tree = HTMLParser(html)
    links = [BASE + "/about-us", BASE + "/contact"]
    signals = _trust_signals(tree, links, [{"@type": "Article",
                                            "author": {"name": "Ahmed Eid"}}])
    assert signals["about_href"] == BASE + "/about-us"
    assert signals["contact_href"] == BASE + "/contact"
    assert signals["contact_methods"] == ["form", "mailto", "tel"]
    assert signals["author"] == "Ahmed Eid"


def test_trust_signals_stay_empty_when_nothing_is_there():
    tree = HTMLParser("<html><body><p>hello</p></body></html>")
    signals = _trust_signals(tree, [BASE + "/blog/post"], [])
    assert signals == {"about_href": None, "contact_href": None,
                       "contact_methods": [], "author": None}

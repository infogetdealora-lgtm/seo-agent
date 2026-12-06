"""Trust checks: About, Contact, byline, dates, and the cannot-tell cases."""
import os
import sys
from types import SimpleNamespace

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from selectolax.lexbor import LexborHTMLParser as HTMLParser  # noqa: E402

from app.core.audit.base import Ctx  # noqa: E402
from app.core.audit.checks import trust  # noqa: E402
from app.core.crawler.extract import _trust_signals  # noqa: E402
from app.core.reports.categories import CATEGORY_OF, CONTENT, STRUCTURED  # noqa: E402

BASE = "https://example.com"


def page(path, *, words=200, links=None, trust_signals=None, schema_types=None,
         article_meta=False, headings=None, date_published=None,
         date_modified=None, status=200, pid=None, schema_json=None):
    extras = {"trust": trust_signals or {},
              "vis": {"schema_types": schema_types or [],
                      "has_article_meta": article_meta},
              "headings": headings or [],
              "date_published": date_published,
              "date_modified": date_modified}
    return SimpleNamespace(id=pid if pid is not None else abs(hash(path)) % 10_000,
                           url=BASE + path, status_code=status, word_count=words,
                           internal_links=links or [], extras=extras,
                           schema_json=schema_json or [])


def ctx(pages):
    return Ctx(pages=pages, all_pages=pages, base_url=BASE, settings=None)


def ids(issues):
    return sorted(i["check_id"] for i in issues)


def test_a_complete_site_raises_nothing():
    home = page("/", links=[BASE + "/about", BASE + "/contact"],
                schema_json=[{"@type": "Organization", "name": "Example", "url": BASE,
                              "logo": BASE + "/logo.png",
                              "sameAs": ["https://x.com/example"]}])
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
    for check_id in ("trust_entity_missing", "trust_entity_incomplete",
                     "trust_entity_off_home", "trust_entity_unknown"):
        assert CATEGORY_OF.get(check_id) == STRUCTURED, check_id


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
                       "contact_methods": [], "author": None,
                       "reputation_links": [], "schema_reviews": False}


ORG_OK = [{"@type": "Organization", "name": "Example", "url": BASE,
           "logo": BASE + "/logo.png", "sameAs": ["https://x.com/example"]}]


def test_complete_entity_markup_on_the_home_page_raises_nothing():
    home = page("/", links=[BASE + "/about", BASE + "/contact"], schema_json=ORG_OK)
    about = page("/about")
    contact = page("/contact", trust_signals={"contact_methods": ["mailto"]})
    issues = ids(trust.run(ctx([home, about, contact])))
    assert not [i for i in issues if i.startswith("trust_entity")]


def test_entity_missing_on_a_real_crawl():
    home = page("/", links=[BASE + "/about", BASE + "/contact"])
    about = page("/about")
    contact = page("/contact", trust_signals={"contact_methods": ["mailto"]})
    others = [page(f"/p{i}") for i in range(3)]
    issues = ids(trust.run(ctx([home, about, contact] + others)))
    assert "trust_entity_missing" in issues
    assert "trust_entity_unknown" not in issues


def test_entity_is_unknown_on_a_tiny_crawl():
    home = page("/")
    issues = ids(trust.run(ctx([home, page("/p1")])))
    assert "trust_entity_unknown" in issues
    assert "trust_entity_missing" not in issues


def test_entity_declared_only_off_the_home_page():
    home = page("/", links=[BASE + "/about", BASE + "/contact"])
    about = page("/about", schema_json=ORG_OK)
    contact = page("/contact", trust_signals={"contact_methods": ["mailto"]})
    assert "trust_entity_off_home" in ids(trust.run(ctx([home, about, contact])))


def test_local_business_without_an_address_is_incomplete():
    node = {"@type": "LocalBusiness", "name": "Example Store",
            "url": BASE, "telephone": "+201000000000"}
    home = page("/", links=[BASE + "/about", BASE + "/contact"], schema_json=[node])
    about = page("/about")
    contact = page("/contact", trust_signals={"contact_methods": ["tel"]})
    issues = [i for i in trust.run(ctx([home, about, contact]))
              if i["check_id"] == "trust_entity_incomplete"]
    assert issues and issues[0]["details"]["missing"] == ["address"]


def test_nested_entity_node_is_found():
    wrapped = [{"@context": "https://schema.org",
                "@graph": [{"@type": "WebSite", "name": "Example", "url": BASE}]}]
    home = page("/", links=[BASE + "/about", BASE + "/contact"], schema_json=wrapped)
    about = page("/about")
    contact = page("/contact", trust_signals={"contact_methods": ["mailto"]})
    issues = ids(trust.run(ctx([home, about, contact])))
    assert "trust_entity_missing" not in issues
    assert "trust_entity_incomplete" not in issues


def test_entity_without_logo_or_same_as_is_thin():
    node = {"@type": "Organization", "name": "Example", "url": BASE}
    home = page("/", links=[BASE + "/about", BASE + "/contact"], schema_json=[node])
    about = page("/about")
    contact = page("/contact", trust_signals={"contact_methods": ["mailto"]})
    issues = ids(trust.run(ctx([home, about, contact])))
    assert "trust_entity_thin" in issues
    assert "trust_entity_incomplete" not in issues


def test_entity_with_logo_and_same_as_is_not_thin():
    node = {"@type": "Organization", "name": "Example", "url": BASE,
            "logo": BASE + "/logo.png", "sameAs": ["https://x.com/example"]}
    home = page("/", links=[BASE + "/about", BASE + "/contact"], schema_json=[node])
    about = page("/about")
    contact = page("/contact", trust_signals={"contact_methods": ["mailto"]})
    assert "trust_entity_thin" not in ids(trust.run(ctx([home, about, contact])))

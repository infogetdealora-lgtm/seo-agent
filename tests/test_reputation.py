"""R99's reputation half: reviews, press, awards, or rating markup."""
import os
import sys
from types import SimpleNamespace

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from selectolax.lexbor import LexborHTMLParser as HTMLParser  # noqa: E402

from app.core.audit.base import Ctx  # noqa: E402
from app.core.audit.checks import trust  # noqa: E402
from app.core.crawler.extract import _trust_signals  # noqa: E402
from app.core.reports.categories import category_of  # noqa: E402

BASE = "https://shop.example"


def sig(**kw):
    base = {"about_href": None, "contact_href": None, "contact_methods": [],
            "author": None, "reputation_links": [], "schema_reviews": False}
    base.update(kw)
    return base


def page(pid, trust_signals, url="/p"):
    return SimpleNamespace(id=pid, url=BASE + url, status_code=200, word_count=400,
                           internal_links=[], extras={"trust": trust_signals})


def ctx(pages):
    return Ctx(pages=pages, all_pages=pages, base_url=BASE, settings=None)


# --- reading the signals ----------------------------------------------------

def test_reputation_page_is_found_from_a_link():
    tree = HTMLParser("<html><body><a href='/reviews'>آراء</a></body></html>")
    got = _trust_signals(tree, ["https://shop.example/reviews"], [])
    assert got["reputation_links"] == ["https://shop.example/reviews"]


def test_awards_and_press_paths_count():
    tree = HTMLParser("<html><body></body></html>")
    got = _trust_signals(tree, ["https://shop.example/awards",
                                "https://shop.example/press",
                                "https://shop.example/p/1"], [])
    assert len(got["reputation_links"]) == 2


def test_rating_markup_counts_as_reputation():
    tree = HTMLParser("<html><body></body></html>")
    got = _trust_signals(tree, [], [{"@type": "Product",
                                     "aggregateRating": {"ratingValue": "4.8"}}])
    assert got["schema_reviews"] is True


def test_plain_markup_is_not_reputation():
    tree = HTMLParser("<html><body></body></html>")
    assert _trust_signals(tree, [], [{"@type": "Article"}])["schema_reviews"] is False


# --- the checks -------------------------------------------------------------

def many(n=6, signals=None):
    return [page(i, signals if signals is not None else sig()) for i in range(n)]


def test_site_without_any_reputation_evidence_is_a_finding():
    issues = trust.run_reputation(ctx(many()))
    assert issues and all(i["check_id"] == "trust_reputation_missing" for i in issues)
    assert issues[0]["severity"] == "medium"


def test_reviews_page_clears_the_finding():
    assert trust.run_reputation(ctx(many(signals=sig(
        reputation_links=["https://shop.example/reviews"])))) == []


def test_rating_markup_clears_the_finding():
    assert trust.run_reputation(ctx(many(signals=sig(schema_reviews=True)))) == []


def test_a_tiny_crawl_says_cannot_tell_instead_of_missing():
    issues = trust.run_reputation_unknown(ctx(many(2)))
    assert issues and all(i["check_id"] == "trust_reputation_unknown" for i in issues)
    assert issues[0]["severity"] == "info"
    assert issues[0]["details"]["reason"] == "crawl_too_small"
    assert trust.run_reputation(ctx(many(2))) == []


def test_checks_are_registered_and_categorised():
    import app.core.audit.checks  # noqa: F401
    from app.core.audit.base import REGISTRY
    for cid in ("trust_reputation_missing", "trust_reputation_unknown"):
        assert cid in REGISTRY
        assert category_of(cid) == "content"

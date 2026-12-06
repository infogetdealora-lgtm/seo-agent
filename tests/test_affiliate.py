"""R281: affiliate links on a page with nothing else on it."""
import os
import sys
from types import SimpleNamespace

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.core.audit.base import Ctx  # noqa: E402
from app.core.audit.checks import affiliate  # noqa: E402
from app.core.crawler.extract import _affiliate_signals  # noqa: E402
from app.core.reports.categories import category_of  # noqa: E402

BASE = "https://shop.example"


def page(pid, words, aff=None, url="/p"):
    extras = {} if aff is None else {"affiliate": aff}
    return SimpleNamespace(id=pid, url=BASE + url, status_code=200,
                           word_count=words, internal_links=[], extras=extras)


def ctx(pages):
    return Ctx(pages=pages, all_pages=pages, base_url=BASE, settings=None)


# --- recognising an affiliate link -----------------------------------------

def test_known_affiliate_host_is_recognised():
    assert _affiliate_signals(["https://www.awin1.com/cread.php?awinmid=1"])["count"] == 1


def test_attribution_parameters_are_recognised():
    for url in ("https://www.amazon.com/dp/X?tag=ahmed-20",
                "https://site.example/p?aff_id=12",
                "https://site.example/p?utm_source=affiliate"):
        assert _affiliate_signals([url])["count"] == 1, url


def test_a_redirect_path_is_recognised():
    assert _affiliate_signals(["https://shop.example/go/product/1"])["count"] == 1


def test_a_plain_outbound_link_is_not_an_affiliate_link():
    assert _affiliate_signals(["https://shop.example/p/1",
                               "https://other.example/about"])["count"] == 0


# --- the finding ------------------------------------------------------------

def test_affiliate_links_with_thin_content_is_a_finding():
    issues = affiliate.run_thin(ctx([page(1, 120, {"count": 6, "sample": []})]))
    assert [i["check_id"] for i in issues] == ["affiliate_thin"]
    assert issues[0]["details"]["affiliate_links"] == 6
    assert issues[0]["severity"] == "medium"


def test_affiliate_links_with_real_content_is_not_a_finding():
    # R282: not every site with an affiliate program is a thin affiliate.
    assert affiliate.run_thin(ctx([page(2, 900, {"count": 6, "sample": []})])) == []


def test_a_page_with_no_affiliate_links_is_never_flagged():
    assert affiliate.run_thin(ctx([page(3, 40, {"count": 0, "sample": []})])) == []
    assert affiliate.run_unknown(ctx([page(4, 0, {"count": 0, "sample": []})])) == []


def test_unmeasured_text_is_cannot_tell_not_thin():
    issues = affiliate.run_unknown(ctx([page(5, 0, {"count": 3, "sample": []})]))
    assert [i["check_id"] for i in issues] == ["affiliate_thin_unknown"]
    assert issues[0]["severity"] == "info"
    assert affiliate.run_thin(ctx([page(6, 0, {"count": 3, "sample": []})])) == []


def test_pages_crawled_before_the_signal_are_silent():
    # No affiliate signal at all: we do not invent one.
    assert affiliate.run_thin(ctx([page(7, 50, None)])) == []
    assert affiliate.run_unknown(ctx([page(8, 0, None)])) == []


def test_checks_are_registered_and_categorised():
    import app.core.audit.checks  # noqa: F401
    from app.core.audit.base import REGISTRY
    for cid in ("affiliate_thin", "affiliate_thin_unknown"):
        assert cid in REGISTRY
        assert category_of(cid) == "content"

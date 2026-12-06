"""R77: the markup's numbers against the text a visitor can read.

The check must catch disagreement, and it must never turn "nothing to compare"
or "no readable text" into a finding.
"""
import os
import sys
from types import SimpleNamespace

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.core import schema_text  # noqa: E402
from app.core.audit.base import Ctx  # noqa: E402
from app.core.audit.checks import schema_match  # noqa: E402
from app.core.reports.categories import category_of  # noqa: E402

BASE = "https://shop.example"
TEXT = ("كرسي مكتبي خشب زان، ارتفاع قابل للتعديل، ضمان سنتين. "
        "الشحن مجاني لكل المحافظات والدفع عند الاستلام متاح كمان.")


def product(price="1,299.00", rating="4.8", count="127", published="2026-11-20"):
    return [{
        "@context": "https://schema.org",
        "@type": "Product",
        "name": "كرسي مكتبي",
        "offers": {"@type": "Offer", "price": price, "priceCurrency": "EGP"},
        "aggregateRating": {"@type": "AggregateRating", "ratingValue": rating,
                            "reviewCount": count},
        "datePublished": published,
    }]


# --- reading the claims -----------------------------------------------------

def test_claims_are_found_through_offers_and_aggregate_rating():
    got = {c["field"]: c["value"] for c in schema_text.claims(product())}
    assert got["price"] == "1299"
    assert got["rating"] == "4.8"
    assert got["count"] == "127"
    assert got["date"] == "2026-11-20"


def test_graph_wrapper_is_walked():
    items = [{"@graph": [{"@type": "Product",
                          "offers": {"@type": "Offer", "price": "250"}}]}]
    assert [c["value"] for c in schema_text.claims(items)] == ["250"]


def test_norm_number_handles_currency_and_arabic_digits():
    assert schema_text.norm_number("EGP 1,299.00") == "1299"
    assert schema_text.norm_number("١٢٩٩") == "1299"
    assert schema_text.norm_number("4.80") == "4.8"
    assert schema_text.norm_number("نص") is None


# --- matching ---------------------------------------------------------------

def test_matching_price_and_rating_are_not_a_finding():
    text = TEXT + " السعر 1,299 جنيه والتقييم 4.8 من 127 مراجعة، نُشر 20 نوفمبر 2026."
    sig = schema_text.compare(product(), text)
    assert sig["claims"] == 4
    assert sig["unmatched"] == []
    assert sig["unknown"] is None


def test_price_that_is_not_on_the_page_is_a_finding():
    text = TEXT + " السعر 999 جنيه فقط والتقييم 4.8 و127 مراجعة، نُشر 20 نوفمبر 2026."
    sig = schema_text.compare(product(price="1299"), text)
    assert [c["field"] for c in sig["unmatched"]] == ["price"]
    assert sig["unmatched"][0]["value"] == "1299"


def test_a_prefix_of_a_bigger_number_does_not_count_as_a_match():
    # 4.8 must not be satisfied by 4.85, and 1299 must not be satisfied by 12990.
    text = TEXT + " التقييم 4.85 والسعر 12990 جنيه."
    fields = [c["field"] for c in schema_text.compare(product(), text)["unmatched"]]
    assert "rating" in fields
    assert "price" in fields


def test_arabic_digits_in_the_page_match_latin_digits_in_the_markup():
    text = TEXT + " السعر ١٢٩٩ جنيه."
    unmatched = schema_text.compare(product(price="1299"), text)["unmatched"]
    assert "price" not in [c["field"] for c in unmatched]


def test_dates_match_in_iso_and_written_forms():
    for form in ("2026-11-20", "20 November 2026", "November 20, 2026",
                 "20/11/2026"):
        text = TEXT + f" نُشر {form}. السعر 1,299 والتقييم 4.8 و127 مراجعة."
        unmatched = schema_text.compare(product(), text)["unmatched"]
        assert "date" not in [c["field"] for c in unmatched], form


def test_no_comparable_claims_is_unknown_not_a_finding():
    items = [{"@type": "Article", "headline": "مقال بلا أسعار"}]
    sig = schema_text.compare(items, TEXT)
    assert sig["unmatched"] == []
    assert sig["unknown"] == "no_comparable_claims"


def test_thin_text_is_unknown_not_a_mismatch():
    sig = schema_text.compare(product(), "سعر")
    assert sig["unmatched"] == []
    assert sig["unknown"] == "text_too_thin"


# --- the check layer --------------------------------------------------------

def page(pid, extras=None, url="/p"):
    return SimpleNamespace(id=pid, url=BASE + url, status_code=200,
                           word_count=120, internal_links=[], extras=extras or {})


def ctx(pages):
    return Ctx(pages=pages, all_pages=pages, base_url=BASE, settings=None)


def ids(issues):
    return sorted(i["check_id"] for i in issues)


def test_check_reports_mismatch_with_the_field_names():
    p = page(1, {"schema_text": {"claims": 2, "unknown": None,
                                 "unmatched": [{"field": "price", "value": "1299"}]}})
    issues = schema_match.run_mismatch(ctx([p]))
    assert ids(issues) == ["schema_text_mismatch"]
    assert issues[0]["details"]["fields"] == ["price"]
    assert issues[0]["severity"] == "high"


def test_check_says_cannot_tell_for_a_page_with_no_signal():
    issues = schema_match.run_unknown(ctx([page(2, {})]))
    assert ids(issues) == ["schema_text_unknown"]
    assert issues[0]["severity"] == "info"
    assert issues[0]["details"]["reason"] == "no_signal"


def test_cannot_tell_is_not_reported_when_a_claim_was_compared_and_matched():
    p = page(3, {"schema_text": {"claims": 2, "unknown": None, "unmatched": []}})
    assert schema_match.run_unknown(ctx([p])) == []
    assert schema_match.run_mismatch(ctx([p])) == []


def test_cannot_tell_is_separate_from_a_mismatch_on_the_same_page():
    p = page(4, {"schema_text": {"claims": 2, "unknown": "text_too_thin",
                                 "unmatched": []}})
    assert ids(schema_match.run_unknown(ctx([p]))) == ["schema_text_unknown"]
    assert schema_match.run_mismatch(ctx([p])) == []


def test_checks_are_registered_and_categorised():
    import app.core.audit.checks  # noqa: F401
    from app.core.audit.base import REGISTRY
    for cid in ("schema_text_mismatch", "schema_text_unknown"):
        assert cid in REGISTRY
        assert category_of(cid) == "structured"


# --- the signal as the crawler stores it ------------------------------------

def test_extract_page_stores_the_comparison_in_extras():
    from app.core.crawler.extract import extract_page
    html = """<html lang="ar"><head><title>كرسي</title>
    <script type="application/ld+json">{"@context":"https://schema.org",
    "@type":"Product","name":"كرسي","offers":{"@type":"Offer","price":"1299"}}</script>
    </head><body><h1>كرسي مكتبي</h1>
    <p>كرسي مكتبي خشب زان بارتفاع قابل للتعديل وضمان سنتين، متوفر بثلاث ألوان
    والشحن مجاني لكل المحافظات مع إمكانية الدفع عند الاستلام.</p>
    <p>السعر النهائي 999 جنيه شامل الضريبة.</p></body></html>"""
    data = extract_page(html, BASE + "/p", BASE)
    sig = data["extras"]["schema_text"]
    assert sig["claims"] >= 1
    assert "price" in [c["field"] for c in sig["unmatched"]]


def test_extract_page_matches_a_price_that_is_written_on_the_page():
    from app.core.crawler.extract import extract_page
    html = """<html lang="ar"><head><title>كرسي</title>
    <script type="application/ld+json">{"@context":"https://schema.org",
    "@type":"Product","name":"كرسي","offers":{"@type":"Offer","price":"1299"}}</script>
    </head><body><h1>كرسي مكتبي</h1>
    <p>كرسي مكتبي خشب زان بارتفاع قابل للتعديل وضمان سنتين، متوفر بثلاث ألوان
    والشحن مجاني لكل المحافظات مع إمكانية الدفع عند الاستلام.</p>
    <p>السعر النهائي 1,299 جنيه شامل الضريبة.</p></body></html>"""
    data = extract_page(html, BASE + "/p", BASE)
    assert data["extras"]["schema_text"]["unmatched"] == []

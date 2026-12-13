"""Dates: every form a real page writes, and «cannot tell» instead of «mismatch».

2026-12-13: the schema said 2026-12-05T02:36:36+00:00 and the page said
«ديسمبر 2026», so the check called 36 healthy couponatkom pages broken. A
mismatch is a claim about the page; it has to be earned.
"""
import pytest

from app.core import schema_text


def article(date="2026-12-05T02:36:36+00:00"):
    return [{"@type": "Article", "datePublished": date,
             "headline": "كود خصم هواوي مصر"}]


TEXT = ("كود خصم هواوي مصر متاح الآن على المتجر. العرض ساري لمدة محدودة، "
        "والأكواد المنشورة حالياً في {}. راجع الشروط قبل الشراء.")


def _unmatched(text):
    return [c for c in schema_text.compare(article(), text)["unmatched"]
            if c["field"] == "date"]


@pytest.mark.parametrize("form", [
    "5 ديسمبر 2026",        # Arabic day first
    "٥ ديسمبر ٢٠٢٦",        # Arabic-Indic digits
    "ديسمبر 5, 2026",       # Arabic month first with a comma
    "ديسمبر ٥، ٢٠٢٦",      # Arabic comma
    "5 December 2026",      # English day first
    "December 5, 2026",     # English month first
    "05/12/2026",           # numeric
    "2026-12-05",           # ISO
    "ديسمبر 2026",          # the month alone, which is what couponatkom writes
])
def test_the_same_day_in_every_written_form_matches(form):
    assert _unmatched(TEXT.format(form)) == [], form


def test_a_different_day_is_still_a_mismatch():
    assert _unmatched(TEXT.format("20 نوفمبر 2026")) != []


def test_a_page_with_no_date_says_cannot_tell():
    text = "كود خصم هواوي مصر متاح الآن على المتجر. العرض ساري لمدة محدودة فقط."
    sig = schema_text.compare(article(), text)
    assert sig["unmatched"] == []
    assert sig["unknown"] == "no_date_in_text"


def test_the_offset_day_counts_too():
    # 02:36 UTC on the 5th is the 5th in Cairo as well, but a +05:00 value can
    # sit on the previous UTC day: both days are the same offer.
    items = [{"@type": "Article", "datePublished": "2026-12-05T01:00:00+05:00"}]
    sig = schema_text.compare(items, TEXT.format("4 ديسمبر 2026"))
    assert [c for c in sig["unmatched"] if c["field"] == "date"] == []


def test_a_price_mismatch_survives_an_unreadable_date():
    items = [{"@type": "Product", "datePublished": "2026-12-05T02:36:36+00:00",
              "offers": {"@type": "Offer", "price": "9999"}}]
    text = ("كود خصم هواوي مصر متاح الآن على المتجر. العرض ساري لمدة محدودة، "
            "السعر 1,299 جنيه والتقييم 4.8 و127 مراجعة.")
    sig = schema_text.compare(items, text)
    assert [c["field"] for c in sig["unmatched"]] == ["price"]


TEXT_DEC = ("عروض فوغا كلوسيت المنشورة حالياً في ديسمبر 2026، جربنا كود MX107 في "
            "1 ديسمبر 2026 ووصل السعر 18.81 ريال، وتمت التجربة بتاريخ 25 نوفمبر 2026.")


def test_a_modified_date_in_a_month_the_page_names_is_not_a_mismatch():
    # couponatkom, page 19277 (2026-12-13): dateModified was the 13th and the
    # page said «ديسمبر 2026» — the same month, so no disagreement.
    items = [{"@type": "Article", "datePublished": "2026-11-25T15:29:19+00:00",
              "dateModified": "2026-12-13T16:46:13+00:00"}]
    assert schema_text.compare(items, TEXT_DEC)["unmatched"] == []


def test_a_modified_date_the_page_never_names_is_cannot_tell():
    # Metadata Google reads from the markup: a page is not obliged to print it,
    # so an absent one is «cannot tell», never «the page disagrees».
    items = [{"@type": "Article", "datePublished": "2026-11-25T15:29:19+00:00",
              "dateModified": "2027-01-10T09:00:00+00:00"}]
    sig = schema_text.compare(items, TEXT_DEC)
    assert sig["unmatched"] == []
    assert sig["unknown"] == "no_date_in_text"


def test_a_published_date_the_page_never_names_is_still_a_mismatch():
    items = [{"@type": "Article", "datePublished": "2027-01-10T09:00:00+00:00"}]
    assert [c["field"] for c in schema_text.compare(items, TEXT_DEC)["unmatched"]] == ["date"]

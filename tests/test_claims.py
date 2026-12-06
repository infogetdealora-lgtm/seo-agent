"""R235: claims are collected for a human, never judged by the tool."""
import os
import sys
from types import SimpleNamespace

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.core.claims import claims, summarise  # noqa: E402


def types(text):
    return [c["type"] for c in claims(text)]


def test_a_statistic_is_collected():
    assert types("نسبة الرضا 98% حسب الاستبيان.") == ["stat"]


def test_a_superlative_is_collected():
    assert types("المنتج الأول في السوق المصري.") == ["superlative"]


def test_a_guarantee_is_collected():
    assert types("المنتج مضمون لمدة سنتين.") == ["guarantee"]


def test_a_freshness_promise_is_collected():
    assert types("يتم التحديث يوميًا من فريقنا.") == ["freshness"]


def test_english_claims_are_collected_too():
    assert "superlative" in types("We are the leading provider in the region.")
    assert "guarantee" in types("It is clinically proven to work.")


def test_a_sentence_with_nothing_checkable_is_ignored():
    assert claims("المنتج لونه أزرق ومتوفر في ثلاثة مقاسات.") == []


def test_the_same_sentence_is_not_collected_twice():
    text = "المنتج الأول في السوق. المنتج الأول في السوق."
    assert len(claims(text)) == 1


def test_a_claim_keeps_its_sentence_and_is_capped():
    out = claims("س" * 500 + " 50% نسبة.")
    assert len(out) == 1
    assert len(out[0]["text"]) <= 300


def test_at_most_twelve_claims_per_page():
    text = " ".join(f"نسبة {i}% من العملاء راضين." for i in range(20))
    assert len(claims(text)) == 12


def test_summarise_marks_pages_without_the_signal_as_unmeasured():
    measured = SimpleNamespace(url="https://x/p1", extras={"claims": [
        {"type": "stat", "text": "98% من العملاء."}]})
    old = SimpleNamespace(url="https://x/p2", extras={})
    got = summarise([measured, old])
    assert got["pages_measured"] == 1
    assert got["pages_unmeasured"] == 1
    assert got["claims"][0]["url"] == "https://x/p1"
    assert "مراجعة" in got["note_ar"]

"""Claims from an AI answer, checked against the site (OpenAEO step 4)."""
from app.core.aeo import accuracy


def test_a_price_is_extracted_with_its_digits_only():
    claims = accuracy.extract_claims("الخطة بتبدأ من 1,200 ريال في الشهر")
    assert claims[0]["kind"] == "amount"
    assert claims[0]["needle"] == "1200"


def test_free_wording_is_a_claim_in_both_languages():
    ar = accuracy.extract_claims("فيه نسخة مجانية للجميع")
    en = accuracy.extract_claims("There is a free tier")
    assert ar[0]["kind"] == "free" and en[0]["kind"] == "free"


def test_a_claim_the_site_carries_matches_even_with_a_thousands_separator():
    checked = accuracy.check_claim({"kind": "amount", "text": "1200", "needle": "1200"},
                                   "الأسعار: 1,200 ريال شهريًا")
    assert checked["matched"] is True
    assert checked["detail"] == ""


def test_a_claim_the_site_does_not_carry_is_flagged_with_a_reason():
    checked = accuracy.check_claim({"kind": "amount", "text": "9999", "needle": "9999"},
                                   "الأسعار: 1,200 ريال شهريًا")
    assert checked["matched"] is False
    assert checked["detail"] == "not_found_on_site"


def test_accuracy_summary_is_a_ratio_and_none_when_there_are_no_claims():
    class Row:
        def __init__(self, m):
            self.matched = m

    assert accuracy.summary([Row(True), Row(False), Row(True)])["accuracy"] == 0.667
    assert accuracy.summary([])["accuracy"] is None

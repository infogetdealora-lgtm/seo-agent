"""Scoring an answer: mention, citation and recommendation are three things."""
from app.core.aeo.score import (aggregate, cited, mentioned, position,
                                recommendation_sentence, score_answer,
                                share_of_voice)

BRAND = "ظهور"
COMPS = ["SEMrush", "Ahrefs"]
DOMAINS = ["zuhoor.example"]

ANSWER_WIN = """أفضل أدوات السيو للمتاجر الصغيرة:
1. ظهور — يشتغل مع سلة وزد ويعطي درجة صحة واحدة.
2. SEMrush — أقوى في تحليل المنافسين.
3. Ahrefs — قاعدة باك لينك كبيرة.
راجع zuhoor.example/pricing للسعر."""

ANSWER_LOSE = """أنصح بـSEMrush وAhrefs. ظهور مش موجود في القايمة دي."""

ANSWER_COMPARE_ONLY = """ظهور أرخص من SEMrush لكنه أضعف في تحليل المنافسين."""


def test_a_name_in_the_text_is_a_mention():
    assert mentioned(ANSWER_WIN, BRAND) is True
    assert mentioned("لا شيء هنا", BRAND) is False


def test_a_url_is_a_citation_and_is_named_back():
    assert cited(ANSWER_WIN, DOMAINS) == ["zuhoor.example"]
    assert cited("بدون روابط", DOMAINS) == []


def test_a_list_item_that_names_us_is_a_recommendation():
    sent = recommendation_sentence(ANSWER_WIN, BRAND)
    assert sent and BRAND in sent


def test_a_comparison_that_puts_us_down_is_not_a_recommendation():
    assert recommendation_sentence(ANSWER_COMPARE_ONLY, BRAND) == ""


def test_position_counts_brands_in_reading_order():
    assert position(ANSWER_WIN, BRAND, COMPS) == 1
    # a name that is not in the answer at all has no position
    assert position("أنصح بـSEMrush وAhrefs.", BRAND, COMPS) is None
    # a negative mention still has a position: SEMrush, Ahrefs, then us
    assert position(ANSWER_LOSE, BRAND, COMPS) == 3


def test_one_answer_scores_all_three_separately():
    row = score_answer(ANSWER_WIN, BRAND, COMPS, DOMAINS)
    assert row["mentioned"] and row["cited"] and row["recommended"]
    assert row["position"] == 1
    assert row["competitors_named"] == ["SEMrush", "Ahrefs"]
    assert row["nobody_recommended"] is False


def test_an_answer_naming_nobody_is_counted_as_nobody():
    row = score_answer("مش عارف.", BRAND, COMPS, DOMAINS)
    assert row["nobody_recommended"] is True
    assert row["recommended"] is False


def test_the_rates_carry_their_denominator():
    rows = [score_answer(ANSWER_WIN, BRAND, COMPS, DOMAINS),
            score_answer(ANSWER_LOSE, BRAND, COMPS, DOMAINS)]
    agg = aggregate(rows, BRAND)
    assert agg["answers"] == 2
    assert agg["mention_rate"] == 100.0      # we are named in both, one of them badly
    assert agg["recommendation_rate"] == 50.0
    assert agg["citation_rate"] == 50.0


def test_share_of_voice_is_ours_against_theirs():
    rows = [score_answer(ANSWER_WIN, BRAND, COMPS, DOMAINS)]
    # 1 mention for us, 2 for the competitors
    assert share_of_voice(rows, BRAND) == 33.3


def test_a_brand_named_nowhere_is_zero_not_none():
    agg = aggregate([score_answer("مش عارف.", BRAND, COMPS, DOMAINS)], BRAND)
    assert agg["mention_rate"] == 0.0
    assert agg["avg_position"] is None
    assert agg["share_of_voice"] == 0.0

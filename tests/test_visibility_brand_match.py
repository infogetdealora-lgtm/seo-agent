"""The mention counter must find a brand whose stored name carries a note."""
import os
os.environ.setdefault("DATABASE_URL", "sqlite:////tmp/vis_brand_test.db")
os.environ.setdefault("SECRET_KEY", "test-secret-key")

from app.core.ai.visibility_probe import brand_variants, judge

ANSWER = ("أفضل أداة سيو للمتاجر في مصر هي عدة أدوات، ومن أشهرها كوبوناتكم "
          "التي تتابع الظهور في جوجل، وأيضًا أدوات أخرى.")


def test_brand_with_bracket_note_still_matches():
    r = judge("أفضل أداة سيو؟", ANSWER, "كوبوناتكم (معمل)", "https://couponatkom.com")
    assert r.mentioned is True
    assert r.position >= 1


def test_brand_without_note_still_matches():
    r = judge("q", ANSWER, "كوبوناتكم", "https://couponatkom.com")
    assert r.mentioned is True


def test_domain_citation_is_separate_from_mention():
    r = judge("q", "جرّب couponatkom.com فهي مفيدة", "كوبوناتكم", "https://couponatkom.com")
    assert r.cited is True


def test_variants_drop_notes_and_keep_head_words():
    v = brand_variants("كوبوناتكم (معمل)")
    assert "كوبوناتكم (معمل)" in v
    assert "كوبوناتكم" in v


def test_unrelated_answer_is_not_a_mention():
    r = judge("q", "أداة سيو أخرى تمامًا", "كوبوناتكم (معمل)", "https://couponatkom.com")
    assert r.mentioned is False and r.cited is False


def test_answer_text_is_kept_for_the_page():
    from app.core.ai.visibility_probe import probe
    out = probe("كوبوناتكم (معمل)", "https://couponatkom.com", ["q"],
                lambda _p: ANSWER, "ar")
    assert out.results[0].answer.startswith("أفضل أداة سيو")
    assert out.mentioned == 1

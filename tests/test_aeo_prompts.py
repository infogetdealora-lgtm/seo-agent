"""The question set: 20-30 buyer questions, branded ones measured not scored."""
from app.core.aeo.prompts import build_questions, scored_questions, KINDS


def _qs(locale="ar"):
    return build_questions(brand="ظهور", category="أدوات سيو للمتاجر",
                           competitors=["SEMrush", "Ahrefs", "Serpstat"],
                           locale=locale, limit=30)


def test_the_set_reaches_the_method_range():
    rows = _qs()
    assert 20 <= len(rows) <= 30, len(rows)


def test_every_question_carries_a_kind_from_the_method():
    for row in _qs():
        assert row["kind"] in KINDS + ("branded",), row["kind"]
        assert row["text"].strip()
        assert row["id"]


def test_branded_questions_are_kept_out_of_the_score():
    rows = _qs()
    branded = [r for r in rows if r["branded"]]
    assert branded, "the accuracy check needs the branded questions"
    assert all(r["kind"] == "branded" for r in branded)
    assert not any(r["branded"] for r in scored_questions(rows))


def test_the_set_is_deterministic_so_a_rerun_compares_like_for_like():
    assert [r["id"] for r in _qs()] == [r["id"] for r in _qs()]
    assert [r["text"] for r in _qs()] == [r["text"] for r in _qs()]


def test_both_languages_are_supported_and_differ():
    ar, en = _qs("ar"), _qs("en")
    assert len(ar) == len(en)
    assert ar[0]["text"] != en[0]["text"]
    assert "Egypt" in en[0]["text"] or "أفضل" in ar[0]["text"]


def test_an_unsupported_locale_is_refused():
    try:
        build_questions(brand="x", category="y", competitors=[], locale="fr")
    except ValueError:
        return
    raise AssertionError("a locale we have no templates for must not pass silently")

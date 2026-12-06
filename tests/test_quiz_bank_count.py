"""The quiz page reads its bank size from the bank, never from a typed number.

The page said «بنك خمسين سؤالًا» while bank.generated.json held 244 questions
(parent, 2026-12-06). The number now comes from the loaded array, and it is the
whole bank - 244 - not byLang, which is 128 Arabic and 116 English.
"""
from pathlib import Path

PAGE = Path(__file__).resolve().parent.parent / "app" / "web" / "static" / "quiz" / "index.html"


def _html():
    return PAGE.read_text(encoding="utf-8")


def test_no_typed_bank_size_in_the_page():
    html = _html()
    assert "خمسين" not in html
    assert "bank of fifty" not in html
    assert "50 سؤالًا في البنك" not in html
    assert "50 questions in the bank" not in html


def test_the_count_comes_from_the_whole_bank_not_from_byLang():
    html = _html()
    assert "bank.questions ? bank.questions.length" in html
    assert "bank.byLang[lang].length" not in html


def test_the_two_strings_the_parent_wrote_are_the_ones_on_the_page():
    html = _html()
    assert "أسئلة من بنك أسئلة متجدد، والاختيارات تتغير مكانها في كل مرة" in html
    assert "questions from a growing question bank, with the options reordered every time" in html
    assert "'عدد الأسئلة في البنك: '" in html
    assert "'Questions in the bank: '" in html


def test_the_loading_placeholders_carry_no_number():
    html = _html()
    assert 'data-t="m1">عدد الأسئلة في البنك: —<' in html
    assert "10 أسئلة في الجلسة" in html or "10 questions per session" in html

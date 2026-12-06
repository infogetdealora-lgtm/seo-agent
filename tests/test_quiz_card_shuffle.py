"""The in-scan quiz card shuffles its options.

Every authored question in quiz.js lists the right answer first (c: 0) and the
card used to render them in that order, so the answer was always the first
option (Ahmed, 2026-12-06: «الإجابة الصح دايمًا أول اختيار»). The card now
draws a fresh order per question and reads the correct slot back from it.

Measured after the fix, three sessions of 15 questions (45 answers):
14 / 12 / 9 / 10 across the four slots, and the same question lands in a
different slot from one session to the next.
"""
from pathlib import Path

CARD = Path(__file__).resolve().parent.parent / "app" / "web" / "static" / "quiz.js"


def _src():
    return CARD.read_text(encoding="utf-8")


def test_card_defines_a_shuffle():
    src = _src()
    assert "function order(n)" in src
    assert "var ord = order(item.a.length)" in src


def test_card_renders_options_through_the_shuffle():
    src = _src()
    assert "ord.forEach(function (src, idx)" in src
    assert "qq(item.a[src])" in src
    assert "item.a.forEach" not in src, "options are rendered in the authored order again"


def test_correct_slot_is_read_after_the_shuffle():
    src = _src()
    assert "var correctAt = ord.indexOf(item.c)" in src
    assert "pick === correctAt" in src
    assert "idx === correctAt" in src


def test_every_authored_question_still_marks_its_own_answer():
    src = _src()
    # the data still carries c: 0; the shuffle is the only thing that moves it
    assert src.count("c: 0,") >= 15

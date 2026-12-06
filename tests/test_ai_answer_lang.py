"""The answer speaks the language of the question, not of the UI.

Measured on the live build 2026-12-06: three Arabic questions in the project
chat came back in English because the reply language followed the account's UI
setting. The question is the thing the person typed, so it decides
(parent, 2026-12-06).
"""
from app.core.ai import chat_context as C


class _Q:
    def filter_by(self, *a, **k):
        return self

    def order_by(self, *a, **k):
        return self

    def group_by(self, *a, **k):
        return self

    def limit(self, *a, **k):
        return self

    def all(self):
        return []

    def first(self):
        return None


class _DB:
    def query(self, *a, **k):
        return _Q()


class _P:
    id = 1
    base_url = "https://example.test"


def test_an_arabic_question_gets_an_arabic_answer_even_on_an_english_ui():
    assert C.answer_lang("إيه أهم مشكلة في الموقع؟", "en") == "ar"


def test_an_english_question_gets_an_english_answer_even_on_an_arabic_ui():
    assert C.answer_lang("what is my biggest issue?", "ar") == "en"


def test_an_arabic_question_that_quotes_an_english_id_is_still_arabic():
    assert C.answer_lang("إيه مشكلة trust_reputation_missing؟", "en") == "ar"


def test_a_question_with_no_letters_falls_back_to_the_ui_language():
    assert C.answer_lang("123!!", "en") == "en"
    assert C.answer_lang("", "ar") == "ar"


def test_arabic_punctuation_alone_counts_as_arabic():
    """«؟» is U+061F, inside the Arabic block: a question typed with Arabic
    punctuation is an Arabic question even when the words are numbers."""
    assert C.answer_lang("؟!؟", "en") == "ar"


def test_the_system_prompt_follows_the_question_not_the_ui():
    ar = C.build_system(_DB(), _P(), C.answer_lang("إيه المشكلة؟", "en"))
    en = C.build_system(_DB(), _P(), C.answer_lang("what now?", "ar"))
    assert "Answer in Arabic" in ar and "Answer in English" not in ar
    assert "Answer in English" in en and "Answer in Arabic" not in en

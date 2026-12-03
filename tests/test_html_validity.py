"""ب3 — HTML validity checks (broken markup, empty H2/H3, truncated text)."""
import os

os.environ.setdefault("DATABASE_URL", "sqlite:////tmp/html_validity.db")

from app.core.audit.base import Ctx  # noqa: E402
from app.core.audit.checks import html_validity  # noqa: E402


class P:
    def __init__(self, pid, url, extras, word_count=400, status_code=200):
        self.id, self.url, self.extras = pid, url, extras
        self.word_count, self.status_code = word_count, status_code


def _ctx(pages):
    return Ctx(pages=pages, all_pages=pages, base_url="https://example.com",
               settings=None)


def _ids(issues):
    return sorted(i["check_id"] for i in issues)


def test_clean_page_has_no_issues():
    p = P(1, "https://example.com/a", {
        "leaked_tags": 0, "empty_headings": 0,
        "text_tail": "This is a complete sentence that ends properly."})
    assert html_validity.run(_ctx([p])) == []


def test_leaked_markup_is_high():
    p = P(2, "https://example.com/b", {"leaked_tags": 3, "empty_headings": 0,
                                       "text_tail": "Done."})
    issues = html_validity.run(_ctx([p]))
    assert _ids(issues) == ["broken_markup"]
    assert issues[0]["severity"] == "high"
    assert issues[0]["details"]["count"] == 3
    assert issues[0]["details"]["url"] == "https://example.com/b"


def test_empty_heading_is_medium():
    p = P(3, "https://example.com/c", {"leaked_tags": 0, "empty_headings": 2,
                                       "text_tail": "Done."})
    issues = html_validity.run(_ctx([p]))
    assert _ids(issues) == ["empty_heading"]
    assert issues[0]["details"]["count"] == 2


def test_truncated_text_needs_a_long_enough_page():
    tail = ("هذا نص طويل ينتهي في منتصف الكلمة تماما بدون أي علامة ترقيم "
            "في آخره على الاطلاق وهنا يقطع")
    long_page = P(4, "https://example.com/d",
                  {"leaked_tags": 0, "empty_headings": 0, "text_tail": tail},
                  word_count=400)
    short_page = P(5, "https://example.com/e",
                   {"leaked_tags": 0, "empty_headings": 0, "text_tail": tail},
                   word_count=40)
    issues = html_validity.run(_ctx([long_page, short_page]))
    assert _ids(issues) == ["text_truncated"]
    assert issues[0]["page_id"] == 4


def test_terminal_punctuation_is_not_truncation():
    p = P(6, "https://example.com/f", {
        "leaked_tags": 0, "empty_headings": 0,
        "text_tail": "نص كامل ينتهي بشكل سليم، وبعدين علامة استفهام؟"})
    assert html_validity.run(_ctx([p])) == []


def test_old_crawl_without_signals_is_skipped():
    """Pages stored before these keys existed must not be reported clean."""
    p = P(7, "https://example.com/g", {"first_paragraph": "x"}, word_count=900)
    assert html_validity.run(_ctx([p])) == []


def test_all_three_checks_are_registered():
    from app.core.audit.base import REGISTRY
    for cid in ("broken_markup", "empty_heading", "text_truncated"):
        assert cid in REGISTRY
        assert REGISTRY[cid].title_ar and REGISTRY[cid].title_en
        assert REGISTRY[cid].fix_ar and REGISTRY[cid].fix_en

"""R49: the HTML the server sends versus the page the browser renders."""
import os
import sys
from types import SimpleNamespace

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.core.audit.base import Ctx  # noqa: E402
from app.core.audit.checks import render  # noqa: E402
from app.core.crawler.fetch import raw_word_count, visible_text  # noqa: E402
from app.core.reports.categories import category_of  # noqa: E402

BASE = "https://example.com"
SHELL = ("<html><body><div id='app'></div>"
         "<script>document.write('x'.repeat(10))</script></body></html>")
FULL = "<html><body>" + "<p>" + ("كلمة " * 200) + "</p></body></html>"


def page(pid, sig, url="/p"):
    extras = {} if sig is None else {"render": sig}
    return SimpleNamespace(id=pid, url=BASE + url, status_code=200, word_count=200,
                           internal_links=[], extras=extras)


def ctx(pages):
    return Ctx(pages=pages, all_pages=pages, base_url=BASE, settings=None)


# --- measuring the two documents -------------------------------------------

def test_visible_text_ignores_scripts_and_tags():
    assert "x" not in visible_text(SHELL)
    assert raw_word_count(SHELL) == 0


def test_raw_word_count_counts_words_in_the_served_html():
    assert raw_word_count(FULL) == 200


# --- the decision -----------------------------------------------------------

def test_shell_plus_rendered_content_is_the_finding():
    cid, details = render.judge(raw_words=5, rendered_words=300, rendered=True)
    assert cid == "js_content_only"
    assert details == {"raw_words": 5, "rendered_words": 300}


def test_content_already_in_the_html_is_not_a_finding():
    assert render.judge(raw_words=300, rendered_words=300, rendered=False)[0] is None


def test_a_thin_page_that_stays_thin_is_not_a_finding():
    # 20 words in the HTML and 30 after rendering: a genuinely short page, not
    # a JavaScript shell.
    assert render.judge(raw_words=20, rendered_words=30, rendered=True)[0] is None


def test_empty_html_without_rendering_is_cannot_tell():
    cid, details = render.judge(raw_words=3, rendered_words=3, rendered=False)
    assert cid == "js_render_unknown"
    assert details["reason"] == "not_rendered"


# --- the check layer --------------------------------------------------------

def test_check_reports_the_finding_with_both_counts():
    issues = render.run_content(ctx([page(1, {"raw_words": 4, "rendered_words": 400,
                                              "rendered": True})]))
    assert [i["check_id"] for i in issues] == ["js_content_only"]
    assert issues[0]["severity"] == "high"
    assert issues[0]["details"]["rendered_words"] == 400


def test_check_says_cannot_tell_when_rendering_never_ran():
    issues = render.run_unknown(ctx([page(2, {"raw_words": 2, "rendered_words": 2,
                                              "rendered": False})]))
    assert [i["check_id"] for i in issues] == ["js_render_unknown"]
    assert issues[0]["severity"] == "info"
    assert render.run_content(ctx([page(3, {"raw_words": 2, "rendered_words": 2,
                                            "rendered": False})])) == []


def test_pages_crawled_before_the_signal_are_cannot_tell_not_missing():
    issues = render.run_unknown(ctx([page(4, None)]))
    assert [i["check_id"] for i in issues] == ["js_render_unknown"]
    assert issues[0]["details"]["reason"] == "no_signal"
    assert render.run_content(ctx([page(5, None)])) == []


def test_a_healthy_page_produces_neither():
    p = page(6, {"raw_words": 300, "rendered_words": 300, "rendered": False})
    assert render.run_content(ctx([p])) == []
    assert render.run_unknown(ctx([p])) == []


def test_checks_are_registered_and_categorised():
    import app.core.audit.checks  # noqa: F401
    from app.core.audit.base import REGISTRY
    for cid in ("js_content_only", "js_render_unknown"):
        assert cid in REGISTRY
        assert category_of(cid) == "technical"

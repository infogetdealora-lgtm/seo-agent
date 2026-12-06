"""R166: does the page show first-hand use, and when can we not tell?"""
import os
import sys
from types import SimpleNamespace

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from selectolax.lexbor import LexborHTMLParser as HTMLParser  # noqa: E402

from app.core.audit.base import Ctx  # noqa: E402
from app.core.audit.checks import experience  # noqa: E402
from app.core.crawler.extract import _experience_signals  # noqa: E402
from app.core.reports.categories import category_of  # noqa: E402

BASE = "https://shop.example"
TEXT = "المنتج ده جربته شهر كامل قبل ما أكتب عنه، والوزن اللي قسته 2.4 كيلو."


def sig(video=False, stats=False, first_person=False):
    return {"video": video, "stats": stats, "first_person": first_person}


def page(pid, words, signals, url="/p"):
    return SimpleNamespace(id=pid, url=BASE + url, status_code=200, word_count=words,
                           internal_links=[], extras={"experience": signals})


def ctx(pages):
    return Ctx(pages=pages, all_pages=pages, base_url=BASE, settings=None)


# --- reading the signals ----------------------------------------------------

def test_first_person_wording_is_detected():
    tree = HTMLParser("<html><body><p>x</p></body></html>")
    assert _experience_signals(tree, TEXT)["first_person"] is True


def test_an_english_first_person_marker_is_detected_too():
    tree = HTMLParser("<html><body><p>x</p></body></html>")
    assert _experience_signals(tree, "I tested it for a month.")["first_person"] is True


def test_an_embedded_video_is_detected():
    tree = HTMLParser('<html><body><iframe src="https://www.youtube.com/embed/x"></iframe></body></html>')
    assert _experience_signals(tree, "")["video"] is True


def test_measured_numbers_are_detected():
    tree = HTMLParser("<html><body><p>x</p></body></html>")
    assert _experience_signals(tree, "الوزن 2.4 كيلو ونسبة الخطأ 12%.")["stats"] is True


def test_plain_marketing_text_has_no_signal():
    tree = HTMLParser("<html><body><p>x</p></body></html>")
    got = _experience_signals(tree, "أفضل منتج في السوق وبسعر ممتاز.")
    assert got == {"video": False, "stats": False, "first_person": False}


# --- the checks -------------------------------------------------------------

def test_a_content_page_with_no_signal_is_a_finding():
    issues = experience.run_missing(ctx([page(1, 800, sig())]))
    assert [i["check_id"] for i in issues] == ["experience_signals_missing"]
    assert issues[0]["severity"] == "low"


def test_any_one_signal_clears_the_finding():
    for s in (sig(video=True), sig(stats=True), sig(first_person=True)):
        assert experience.run_missing(ctx([page(2, 800, s)])) == []


def test_a_short_page_is_cannot_tell_not_a_finding():
    issues = experience.run_unknown(ctx([page(3, 80, sig())]))
    assert [i["check_id"] for i in issues] == ["experience_unknown"]
    assert issues[0]["severity"] == "info"
    assert issues[0]["details"]["reason"] == "text_too_short"
    assert experience.run_missing(ctx([page(4, 80, sig())])) == []


def test_pages_without_the_signal_are_silent():
    p = SimpleNamespace(id=5, url=BASE + "/p", status_code=200, word_count=800,
                        internal_links=[], extras={})
    assert experience.run_missing(ctx([p])) == []
    assert experience.run_unknown(ctx([p])) == []


def test_checks_are_registered_and_categorised():
    import app.core.audit.checks  # noqa: F401
    from app.core.audit.base import REGISTRY
    for cid in ("experience_signals_missing", "experience_unknown"):
        assert cid in REGISTRY
        assert category_of(cid) == "content"

"""WCAG 2.4.7 / 2.4.4 / 2.5.8, judged from measured facts (R257)."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.core.visual.checks import (  # noqa: E402
    MIN_TARGET_PX, a11y_findings, findings)


def m(*, focus=None, links=None, targets=None, focusables=3):
    return {"vw": 1440, "vh": 900, "els": [], "texts": [], "rows": [],
            "palette": {"theme": None, "vars": []}, "colorUse": {},
            "a11y": {"focusables": focusables, "focus": focus or [],
                     "links": links or [], "targets": targets or []}}


def ids(out):
    return sorted(f["check_id"] for f in out)


# --- 2.4.7 focus visible ----------------------------------------------------

def test_element_that_looks_the_same_on_focus_is_a_finding():
    out = a11y_findings(m(focus=[{"sel": "a.nav", "tag": "a", "text": "الرئيسية",
                                  "changed": False, "outline": False,
                                  "indicator": False}]))
    assert ids(out) == ["vis_focus_missing"]
    assert out[0]["selector"] == "a.nav"


def test_an_outline_alone_counts_as_an_indicator():
    out = a11y_findings(m(focus=[{"sel": "button.cta", "tag": "button", "text": "اشتر",
                                  "changed": False, "outline": True,
                                  "indicator": True}]))
    assert out == []


def test_a_changed_style_without_an_outline_counts_too():
    out = a11y_findings(m(focus=[{"sel": "input#q", "tag": "input", "text": "",
                                  "changed": True, "outline": False,
                                  "indicator": True}]))
    assert out == []


def test_a_page_with_no_focusable_elements_produces_nothing():
    assert a11y_findings(m(focus=[], focusables=0)) == []


# --- 2.4.4 link purpose -----------------------------------------------------

def test_generic_link_text_is_a_finding():
    out = a11y_findings(m(links=[{"sel": "a.more", "text": "اضغط هنا", "aria": "",
                                  "title": "", "imgAlt": None, "href": "/p"}]))
    assert ids(out) == ["vis_link_purpose"]


def test_english_generic_text_is_caught_too():
    out = a11y_findings(m(links=[{"sel": "a.x", "text": "Read more", "aria": "",
                                  "title": "", "imgAlt": None, "href": "/p"}]))
    assert ids(out) == ["vis_link_purpose"]


def test_descriptive_text_is_not_a_finding():
    out = a11y_findings(m(links=[{"sel": "a.p", "text": "أسعار الشحن", "aria": "",
                                  "title": "", "imgAlt": None, "href": "/ship"}]))
    assert out == []


def test_an_icon_link_with_an_aria_label_is_not_a_finding():
    out = a11y_findings(m(links=[{"sel": "a.icon", "text": "", "aria": "واتساب",
                                  "title": "", "imgAlt": None, "href": "/wa"}]))
    assert out == []


def test_an_empty_link_with_no_name_is_a_finding():
    out = a11y_findings(m(links=[{"sel": "a.empty", "text": "", "aria": "",
                                  "title": "", "imgAlt": None, "href": "/x"}]))
    assert ids(out) == ["vis_link_purpose"]
    assert out[0]["extra"]["empty"] is True


# --- 2.5.8 target size ------------------------------------------------------

def test_small_target_is_a_finding():
    out = a11y_findings(m(targets=[{"sel": "a.s", "tag": "a", "text": "×",
                                    "w": 16, "h": 16, "inlineLink": False,
                                    "crowded": True}]))
    assert ids(out) == ["vis_touch_small"]
    assert out[0]["value"] == "16x16"


def test_exactly_24_by_24_passes():
    out = a11y_findings(m(targets=[{"sel": "a.ok", "tag": "a", "text": "اشتر",
                                    "w": MIN_TARGET_PX, "h": MIN_TARGET_PX,
                                    "inlineLink": False, "crowded": True}]))
    assert out == []


def test_inline_link_inside_a_sentence_is_exempt():
    out = a11y_findings(m(targets=[{"sel": "a.inline", "tag": "a", "text": "هنا",
                                    "w": 18, "h": 18, "inlineLink": True,
                                    "crowded": True}]))
    assert out == []


def test_the_spacing_exception_clears_a_small_target():
    # WCAG 2.5.8: a small target with a clear 24px circle around it passes.
    out = a11y_findings(m(targets=[{"sel": "a.spaced", "tag": "a", "text": "×",
                                    "w": 16, "h": 16, "inlineLink": False,
                                    "crowded": False}]))
    assert out == []


def test_generic_text_inside_a_sentence_is_judged_with_its_context():
    # WCAG 2.4.4 lets the sentence supply the purpose for an inline link.
    out = a11y_findings(m(links=[{"sel": "a.inline", "text": "هنا", "aria": "",
                                  "title": "", "imgAlt": None, "href": "/x",
                                  "inline": True}]))
    assert out == []


def test_findings_include_the_accessibility_part():
    mm = m(focus=[{"sel": "a.nav", "tag": "a", "text": "x", "changed": False,
                   "outline": False, "indicator": False}])
    assert "vis_focus_missing" in ids(findings(mm))


def test_checks_are_registered_with_a_severity():
    from app.core.visual.checks import SEVERITY_OF, VISUAL_IDS
    for cid in ("vis_focus_missing", "vis_link_purpose", "vis_touch_small"):
        assert cid in VISUAL_IDS
        assert SEVERITY_OF[cid] == "medium"

"""One header means one animation at every width (Ahmed, items 64/79).

The shrink lived behind `@media (min-width:641px)`, so a phone kept the 58px
card while a desktop went to 52 — the same animation in both shells, but not
the same on both screens. Measured at 390 before the fix: 58, after: 52.
"""
import pathlib

ROOT = pathlib.Path(__file__).resolve().parents[1]
CSS = (ROOT / "app/web/static/z-header.css").read_text(encoding="utf-8")
JS = (ROOT / "app/web/static/z-header.js").read_text(encoding="utf-8")


def test_the_shrunk_card_is_not_behind_a_min_width():
    rule = "header.zh-scrolled .in,\nheader.zh-scrolled .hd{height:var(--zh-h-scrolled)"
    assert rule in CSS
    # the rule must not sit inside a min-width block: find it, then look back
    at = CSS.index(rule)
    window = CSS[max(0, at - 200):at]
    assert "@media (min-width:641px){" not in window


def test_the_two_heights_and_the_easing_are_the_ones_measured():
    assert "--zh-h:58px" in CSS and "--zh-h-scrolled:52px" in CSS
    assert "transition:height .22s cubic-bezier(.2,.8,.2,1)" in CSS


def test_the_scroll_listener_cannot_jank_the_page():
    assert "passive: true" in JS
    assert "requestAnimationFrame" in JS
    assert "y > 8" in JS  # a dead zone, so a bounce does not flip the class


def test_motion_is_off_for_anyone_who_asks():
    assert "@media (prefers-reduced-motion:reduce)" in CSS
    tail = CSS[CSS.index("@media (prefers-reduced-motion:reduce)"):]
    assert "animation:none!important;transition:none!important" in tail

"""Defect 58: a counting number must not push the layout while it counts.

Measured on the live landing page before the fix: the first dashboard counter
grew 52.2px → 66.6px («0.0K» → «12.4K») and the second 15px → 43.2px
(«0» → «864») on desktop, 41.8 → 53.3 and 11.5 → 34.6 on a 390px viewport.

The fix reserves the final string's width before the count starts and uses
tabular figures, so offsetWidth does not change. These tests keep the
mechanism in place.
"""
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
JS = (ROOT / "app" / "web" / "static" / "landing-count.js").read_text(encoding="utf-8")
# The dashboard mock on the landing page carries its own count() in the template;
# that is the counter that was measured jumping 52.2px -> 66.6px on live.
PERSONAS = (ROOT / "app" / "web" / "templates" / "partials" / "landing_personas.html").read_text(encoding="utf-8")
CSS = (ROOT / "app" / "web" / "static" / "landing-sections.css").read_text(encoding="utf-8")


def test_the_width_is_reserved_before_the_count_starts():
    assert "function reserve(el, text)" in JS
    # measured on the element itself: the final string, then the start value back
    assert "el.textContent = text;" in JS
    assert "el.style.minWidth = Math.ceil(w) + 'px'" in JS
    # and reserve() runs before the animation loop, not after it
    assert JS.index("reserve(el, fmt(p.num, p));") < JS.index("requestAnimationFrame(step)")


def test_the_numbers_use_tabular_figures():
    assert "font-variant-numeric:tabular-nums" in CSS
    assert ".zsd-kpi b" in CSS and ".stat b[data-count]" in CSS


def test_a_zero_value_never_skips_the_reservation():
    # reserve() runs for every counter, including one whose value is 0 today:
    # the string can change later (a fresh sync) without moving the layout.
    body = JS[JS.index("function animate(el)"):JS.index("function onScreen(el)")]
    assert "reserve(el, fmt(p.num, p));" in body
    assert "if (reduce)" in body and body.index("reserve(") < body.index("if (reduce)")


def test_the_dashboard_mock_reserves_before_the_section_is_on_screen():
    # Reserved at script run, not on intersection: the first paint already has
    # the final width, so even the first reading cannot differ from the last.
    assert "reserveWidth(document.getElementById('zsd-imp'), IMP);" in PERSONAS
    assert PERSONAS.index("reserveWidth(document.getElementById('zsd-imp')") < PERSONAS.index("IntersectionObserver")


def test_the_landing_dashboard_mock_reserves_its_width_too():
    body = PERSONAS[PERSONAS.index("function count(el, to, suffix)"):PERSONAS.index("function fmt(v)")]
    assert "minWidth" in body
    assert "getBoundingClientRect().width" in body
    # the reservation has to happen before the animation starts
    assert body.index("minWidth") < body.index("var t0 = null")

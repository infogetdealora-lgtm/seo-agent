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
    # measured on the element itself: the final string goes in, the width is
    # read, the original string goes back.
    assert "todo[i].el.textContent = fmt(todo[i].p.num, todo[i].p)" in JS
    assert "item.w = item.el.getBoundingClientRect().width;" in JS
    assert "if (item.w) item.el.style.minWidth = Math.ceil(item.w) + 'px';" in JS
    # the whole reservation happens before any animation frame is requested
    assert (JS.index("todo[i].el.textContent = fmt(todo[i].p.num, todo[i].p)")
            < JS.index("item.w = item.el.getBoundingClientRect().width;")
            < JS.index("if (item.w) item.el.style.minWidth"))
    # and the counter only starts after its width is pinned
    assert JS.index("item.el.style.minWidth") < JS.index("start(item);")


def test_the_numbers_use_tabular_figures():
    assert "font-variant-numeric:tabular-nums" in CSS
    assert ".zsd-kpi b" in CSS and ".stat b[data-count]" in CSS


def test_a_zero_value_never_skips_the_reservation():
    # The reservation runs for every counter, including one whose value is 0
    # today: the string can change later (a fresh sync) without moving the
    # layout. Nothing in the loop filters on the number.
    body = JS[JS.index("function tick()"):JS.index("var queued = false;")]
    assert "item.el.style.minWidth" in body
    assert body.index("minWidth") < body.index("start(item)")
    assert "num === 0" not in body and "!p.num" not in body


def test_the_count_up_costs_one_loop_and_ten_writes_a_second():
    # 27 counters each writing every frame laid the page out 60 times a second
    # (measured: 614ms scripting, 3606ms main-thread total on the live page).
    # One loop, ten updates a second.
    assert "ts - last >= 100" in JS
    assert JS.count("requestAnimationFrame(step)") == 2   # start + keep going
    assert "active.push(" in JS and "var active = [];" in JS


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


def test_an_above_the_fold_section_is_never_hidden():
    # Hiding the hero painted the largest element at opacity 0 and held back
    # LCP until the script ran and the fade ended.
    REVEAL = (ROOT / "app" / "web" / "static" / "landing-reveal.js").read_text(encoding="utf-8")
    assert "function inView(el)" in REVEAL
    assert ".filter(function (s) {" in REVEAL and "return !inView(s);" in REVEAL
    # the filter has to run before the class that hides sections goes on
    assert REVEAL.index("return !inView(s);") < REVEAL.index("root.classList.add('reveal-on')")


def test_the_case_switch_does_not_scroll_on_load():
    # On a phone the page jumped 6,863px down on load, past the hero, because
    # apply() scrolled. Only a reader's own switch may move the page.
    SWITCH = (ROOT / "app" / "web" / "static" / "landing-case-switch.js").read_text(encoding="utf-8")
    assert "function apply(scroll)" in SWITCH
    assert "if (scroll && narrow.matches" in SWITCH
    assert "apply(true);" in SWITCH      # the button and the arrow keys
    assert "apply(false);" in SWITCH     # first paint


def test_the_dashboard_counters_share_the_one_loop():
    # dashboard.html loads count-up.js; it had the same per-frame write as the
    # landing file and gets the same treatment.
    DASH = (ROOT / "app" / "web" / "static" / "count-up.js").read_text(encoding="utf-8")
    assert "ts - last >= 100" in DASH
    assert "var active = [];" in DASH and "active.push(" in DASH
    assert DASH.count("requestAnimationFrame(step)") == 2

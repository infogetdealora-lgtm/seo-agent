"""Item 40: a right/left switch between the two landing case studies.

The switch is markup plus a small script; that the cards actually swap on the
live page is a browser measurement after deploy, not something a unit test can
prove.
"""
import os

os.environ.setdefault("DATABASE_URL", "sqlite:////tmp/cs_switch.db")
os.environ.setdefault("ENCRYPTION_KEY", "3rZ8kM0aWQ2yTn5vBc1xLp7dHs4jFg6uKe9oRi2tYq8=")
from fastapi.testclient import TestClient  # noqa: E402

from app.main import app  # noqa: E402

client = TestClient(app)


def _case(html):
    return html.split('id="case-study"', 1)[1].split("</section>", 1)[0]


def test_the_section_has_a_two_way_switch():
    case = _case(client.get("/landing").text)
    assert 'class="cs-switch"' in case
    assert case.count('class="cs-nav"') == 2
    assert 'data-cs-dir="-1"' in case and 'data-cs-dir="1"' in case


def test_the_switch_says_which_study_is_shown_and_is_announced():
    case = _case(client.get("/landing").text)
    assert 'class="cs-count" aria-live="polite"' in case
    assert "دراسة ١ من ٢" in case and "Study 1 of 2" in case


def test_the_cards_stay_side_by_side_and_the_script_is_loaded():
    html = client.get("/landing").text
    assert '<div class="cs-grid">' in _case(html)
    assert "/static/landing-case-switch.js" in html


def test_the_script_rotates_the_cards_and_the_css_has_the_control():
    js = open("app/web/static/landing-case-switch.js", encoding="utf-8").read()
    assert "data-cs-dir" in js and "cs-active" in js and "appendChild" in js
    assert "prefers-reduced-motion" in open(
        "app/web/static/landing-sections.css", encoding="utf-8").read()
    css = open("app/web/static/landing-sections.css", encoding="utf-8").read()
    assert ".cs-switch{" in css and ".cs-grid.cs-flip{" in css

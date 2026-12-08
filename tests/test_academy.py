"""Item 60: the academy is built only from the seven book summaries."""
import html as htmllib
import json
import os
import pathlib

os.environ.setdefault("DATABASE_URL", "sqlite:////tmp/academy.db")
os.environ.setdefault("ENCRYPTION_KEY", "3rZ8kM0aWQ2yTn5vBc1xLp7dHs4jFg6uKe9oRi2tYq8=")
from fastapi.testclient import TestClient  # noqa: E402

from app.main import app  # noqa: E402

client = TestClient(app)
ROOT = pathlib.Path(__file__).resolve().parents[1]
DATA = json.loads((ROOT / "app/data/academy_lessons.json").read_text(encoding="utf-8"))


def test_every_item_has_a_faithful_english_twin():
    for lesson in DATA:
        assert len(lesson["items_en"]) == len(lesson["items"]), lesson["key"]


def test_seven_books_with_a_source_on_each():
    assert len(DATA) == 7
    for lesson in DATA:
        assert lesson["source"], lesson["key"]
        assert len(lesson["items"]) >= 10, lesson["key"]


def test_the_page_renders_every_lesson_and_item():
    page = client.get("/academy").text
    html = htmllib.unescape(page)
    assert page.count('class="ac-lesson"') == 7
    # every item carries both languages now
    assert page.count('class="zi zi-check"') == sum(len(x["items"]) for x in DATA)
    assert page.count('class="en"') >= sum(len(x["items_en"]) for x in DATA)
    for lesson in DATA:
        assert lesson["source"] in html


def test_the_academy_keeps_the_site_stylesheet_order():
    html = client.get("/academy").text
    names = [l.split("/static/")[1].split("?")[0]
             for l in html.splitlines() if "stylesheet" in l]
    assert names.index("gold-accent.css") > names.index("z-icons.css")
    assert names[-1] == "z-touch.css"


def test_the_page_carries_the_language_toggle():
    """Without these rules both languages render at once (seen live at 12:08)."""
    page = client.get("/academy").text
    assert '.en{display:none}' in page
    assert 'html[lang="en"] .en{display:inline}' in page
    assert 'html[lang="en"] .ar{display:none}' in page


def test_no_landing_stem_leaks_into_the_lesson_titles():
    """landing-sections.css puts an h2::after stem on every h2; in the academy
    flex title it rendered as a stray violet dash."""
    page = client.get("/academy").text
    assert ".ac-lesson h2::after{content:none}" in page

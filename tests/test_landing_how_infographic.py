"""The #how infographic: four drawn steps, nothing to click (ج-41).

The section must show the four steps as drawn elements, not as a tab widget:
no role=tab, no tabindex, no hidden panels. The 390px overflow check is a live
measurement after deploy, not something a unit test can prove.
"""
import os

os.environ.setdefault("DATABASE_URL", "sqlite:////tmp/how_ig.db")
os.environ.setdefault("ENCRYPTION_KEY", "3rZ8kM0aWQ2yTn5vBc1xLp7dHs4jFg6uKe9oRi2tYq8=")
from fastapi.testclient import TestClient  # noqa: E402

from app.main import app  # noqa: E402

client = TestClient(app)


def _how(html):
    return html.split('id="how"', 1)[1].split("</section>", 1)[0]


def test_the_section_draws_four_steps():
    r = client.get("/landing")
    assert r.status_code == 200
    how = _how(r.text)
    assert how.count('class="ig-step"') == 4
    for label in ("اربط Search Console", "افحص", "شوف المشاكل بالأولوية", "نفّذ ووافق"):
        assert label in how


def test_the_infographic_has_no_tabs():
    how = _how(client.get("/landing").text)
    assert 'role="tab"' not in how
    assert "tabindex" not in how
    assert "<button" not in how.split('class="ig-flow"', 1)[1].split("</ol>", 1)[0]


def test_the_stylesheet_carries_the_layout_and_a_two_column_breakpoint():
    css = open("app/web/static/landing-sections.css", encoding="utf-8").read()
    assert ".ig-flow{" in css and "repeat(4,minmax(0,1fr))" in css
    assert "@media(max-width:640px)" in css
    # the connectors must be off where the grid is two columns
    tail = css.split(".ig-flow{", 1)[1]
    assert ".ig-step::after{content:none}" in tail

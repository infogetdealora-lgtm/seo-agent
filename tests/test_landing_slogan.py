"""Item 46: Dr Ahmed's own brand line stays in the hero."""
import os

os.environ.setdefault("DATABASE_URL", "sqlite:////tmp/slogan.db")
os.environ.setdefault("ENCRYPTION_KEY", "3rZ8kM0aWQ2yTn5vBc1xLp7dHs4jFg6uKe9oRi2tYq8=")
from fastapi.testclient import TestClient  # noqa: E402

from app.main import app  # noqa: E402

client = TestClient(app)


def test_the_hero_carries_the_slogan_once_per_language_block():
    html = client.get("/landing").text
    hero = html.split('<h1>', 1)[1].split('</h1>', 1)[1].split('</p>', 1)[0]
    assert 'class="hero-slogan"' in hero
    # Arabic keeps Dr Ahmed's own wording; English carries the line he picked.
    assert hero.count("ظهور موقعك في النور") == 1
    assert "Zuhoor — bring your site into the light" in hero
    assert 'dir="rtl" lang="ar">ظهور موقعك في النور' not in hero.split('class="en"', 1)[1][:120]


def test_the_slogan_style_exists():
    html = client.get("/landing").text
    assert ".hero-slogan{" in html

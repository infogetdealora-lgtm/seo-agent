"""Stylesheets carry a cache-busting key (parent, 2026-12-05).

A returning browser kept the old tokens.css and went on drawing 1.37:1 borders
after the token itself was fixed to 3.07:1."""
import os
import re

os.environ.setdefault("DATABASE_URL", "sqlite:////tmp/asset_v.db")
os.environ.setdefault("SECRET_KEY", "test-secret-key")
from fastapi.testclient import TestClient  # noqa: E402

from app.main import app  # noqa: E402

client = TestClient(app)
LINK = re.compile(r'href="/static/[a-z0-9-]+\.css([^"]*)"')


def _links(path):
    r = client.get(path, follow_redirects=True)
    assert r.status_code == 200
    return LINK.findall(r.text), r.text


def test_every_stylesheet_on_the_landing_is_versioned():
    queries, text = _links("/")
    assert queries, "no stylesheet links found"
    assert all(q.startswith("?v=") for q in queries), queries
    assert 'href="/static/tokens.css?v=' in text


def test_every_stylesheet_on_an_app_page_is_versioned():
    queries, text = _links("/login")
    assert queries
    assert all(q.startswith("?v=") for q in queries), queries
    assert 'href="/static/tokens.css?v=' in text


def test_the_key_is_one_value_across_pages():
    from app.web.routes import asset_v
    a, _ = _links("/")
    b, _ = _links("/login")
    key = "?v=" + asset_v()
    assert key in a and key in b

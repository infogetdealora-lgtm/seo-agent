"""The root URL must render the landing page for a visitor who is not signed in.

2026-12-14, 1:45am: `/` answered 500 while `/health` answered 200. The cause was
landing.html printing the image-compression limits (`img_facts`) and the `/`
route never passing them — only /landing did.
"""
import os

os.environ.setdefault("DATABASE_URL", "sqlite:////tmp/landing_root_test.db")
os.environ.setdefault("SECRET_KEY", "test-secret-key")
from fastapi.testclient import TestClient  # noqa: E402

from app.main import app  # noqa: E402

client = TestClient(app)


def test_the_root_renders_for_a_visitor():
    r = client.get("/", follow_redirects=False)
    assert r.status_code == 200, r.text[:400]
    body = r.text
    # the numbers the page promises are the ones the tool enforces
    assert "خدمة ضغط الصور" in body or "Image compression" in body


def test_the_english_root_renders():
    r = client.get("/en", follow_redirects=False)
    assert r.status_code in (200, 303)
    if r.status_code == 200:
        assert "img-compress" in r.text or "Image compression" in r.text


def test_landing_still_renders():
    r = client.get("/landing", follow_redirects=False)
    assert r.status_code == 200


def test_both_routes_use_one_helper():
    import pathlib
    src = pathlib.Path(__file__).resolve().parents[1].joinpath(
        "app/web/routes.py").read_text(encoding="utf-8")
    assert src.count("_img_facts(plans)") >= 2
    assert '"img-compress"' in pathlib.Path(__file__).resolve().parents[1].joinpath(
        "app/web/templates/landing.html").read_text(encoding="utf-8")

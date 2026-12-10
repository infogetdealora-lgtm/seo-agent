"""The sitemap's lastmod has to be a date someone meant, not the build time.

A lastmod that moves on every deploy while the words do not change is a field
Google learns to ignore. Each recorded date is pinned to the hash of the page's
template: edit the page and this test fails until the date is bumped with it.
"""
import hashlib
import re

from fastapi.testclient import TestClient

from app.main import app
from app.web.page_dates import PAGE_TEMPLATES, SITEMAP_PAGES


def test_every_recorded_page_still_matches_its_hash():
    for path, (stamp, recorded) in SITEMAP_PAGES.items():
        src = open(PAGE_TEMPLATES[path], "rb").read()
        assert hashlib.sha256(src).hexdigest() == recorded, (
            f"{PAGE_TEMPLATES[path]} changed - bump its date in "
            f"app/web/page_dates.py and paste the new hash")
        assert re.match(r"^\d{4}-\d{2}-\d{2}$", stamp), stamp


def test_the_sitemap_carries_the_date():
    xml = TestClient(app).get("/sitemap.xml").text
    locs = re.findall(r"<loc>([^<]+)</loc>", xml)
    assert locs
    for block in re.findall(r"<url>.*?</url>", xml):
        if "lastmod" in block:
            assert re.search(r"<lastmod>\d{4}-\d{2}-\d{2}</lastmod>", block)
    assert "<lastmod>2026-12-10</lastmod>" in xml


def test_a_page_without_words_is_not_in_the_sitemap():
    from app import i18n
    xml = TestClient(app).get("/sitemap.xml").text
    for slug in ("pricing", "features", "about", "faq", "terms", "blog"):
        if not (i18n.catalog("ar").get(f"page.{slug}.body") or "").strip():
            assert f"/{slug}<" not in xml, slug


def test_an_empty_page_answers_and_says_noindex():
    c = TestClient(app)
    for slug in ("pricing", "blog"):
        r = c.get(f"/{slug}")
        assert r.status_code == 200, slug
        assert '<meta name="robots" content="noindex">' in r.text, slug
        r_en = c.get(f"/en/{slug}")
        assert r_en.status_code == 200 and "noindex" in r_en.text

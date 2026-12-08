"""A number on the landing page must come from a real source (د. أحمد, 8 December).

The checks card used to say «20 فحصًا تقنيًا لكل صفحة» while the audit registry
holds 110 checks and mixes per-page with per-crawl ones: there is no stable
per-page number to print, so the card states the fact without a figure.
"""
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LANDING = (ROOT / "app" / "web" / "templates" / "landing.html").read_text(encoding="utf-8")


def test_the_checks_card_carries_no_invented_number():
    assert 'data-count="20"' not in LANDING
    assert "فحوص تقنية كاملة لكل صفحة" in LANDING
    assert "a full technical check on every page" in LANDING


def test_the_dead_progress_line_is_gone():
    for loc in ("ar", "en"):
        text = (ROOT / "app" / "locales" / (loc + ".json")).read_text(encoding="utf-8")
        assert "project.crawl_progress" not in text

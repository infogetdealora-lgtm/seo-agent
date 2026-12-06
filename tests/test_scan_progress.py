"""The scan screen has to show progress, not just a coloured div.

Measured on the live build 2026-12-06 while the API said status=running and
1000/1000 pages: the page had zero [role=progressbar], and the counter read
"of — pages" because the denominator fell back to 0 (parent, 2026-12-06).
"""
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TPL = (ROOT / "app" / "web" / "templates" / "project.html").read_text(encoding="utf-8")
JS = (ROOT / "app" / "web" / "static" / "crawl-live.js").read_text(encoding="utf-8")


def test_the_crawl_bar_is_a_real_progressbar():
    assert 'role="progressbar"' in TPL
    assert 'aria-valuenow=' in TPL
    assert 'aria-valuemax="100"' in TPL


def test_the_javascript_keeps_aria_valuenow_in_step():
    assert "setAttribute('aria-valuenow'" in JS


def test_the_denominator_falls_back_to_the_run_cap():
    assert "crawl_progress.cap if crawl_progress and crawl_progress.cap else eff_cap" in TPL

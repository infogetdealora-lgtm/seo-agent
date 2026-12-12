"""A chunk counts the pages it fetched, not the pages the run already had.

Run 79 (2026-12-12): the scan was chunked at ten pages, and the page loop
compared `len(seen) < max_pages`. On a resume `seen` already holds every stored
page, so the second chunk saw ten stored pages, decided its ten were done, and
fetched nothing — five jobs ran, the scan stayed at 10 of 40.
"""
import pathlib

ROOT = pathlib.Path(__file__).resolve().parents[1]
CRAWL = (ROOT / "app/core/crawler/crawl.py").read_text(encoding="utf-8")


def test_the_chunk_limit_counts_new_pages():
    assert '_new = {"n": 0}' in CRAWL
    assert 'while queue and _new["n"] < max_pages:' in CRAWL
    assert 'len(batch) < workers * 2 and _new["n"] < max_pages' in CRAWL
    assert "_new[\"n\"] += 1" in CRAWL
    assert "while queue and len(seen) < max_pages:" not in CRAWL, \
        "seen includes the run's stored pages, so this stops every resumed chunk"


def test_the_counter_on_screen_uses_the_scan_cap():
    assert "_scan_cap = int(pace_pages or max_pages)" in CRAWL
    assert "_pg.crawl(run.id, len(seen), _scan_cap)" in CRAWL

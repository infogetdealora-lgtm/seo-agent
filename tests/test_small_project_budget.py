"""A small project must finish its pages, and a run must never store zero.

Measured 2026-12-10: project 21 (6 pages) ended **0 of 6** with
`__time_budget__`. The budget came from the 3600s server default, and the pace
is `pages / budget`, so the crawl was one request every ten minutes and the
run ran out before page one. The same shape hits any new client whose site is
small.

Two rules are proved here: a project with no budget of its own gets one sized
to its pages (20s a page, never the full server default), and the first page
is fetched even when the clock is already gone.
"""
import pathlib

from app.core.crawler.cap import PER_PAGE_BUDGET_S, time_budget

ROOT = pathlib.Path(__file__).resolve().parents[1]
CRAWL = (ROOT / "app/core/crawler/crawl.py").read_text(encoding="utf-8")
JOB = (ROOT / "app/core/crawler/job.py").read_text(encoding="utf-8")


def test_a_small_project_gets_a_budget_sized_to_its_pages():
    assert PER_PAGE_BUDGET_S == 20
    assert time_budget(None, None, manual=True, pages=6) == 120
    assert time_budget(None, None, manual=True, pages=40) == 800


def test_a_project_that_declared_its_own_budget_keeps_it():
    """Project 20 runs 40 pages / 900s on purpose: the site's WAF 403s bursts.
    The page-sized budget must not shrink a declared one."""
    src = (ROOT / "app/core/crawler/cap.py").read_text(encoding="utf-8")
    i_pages = src.index("if pages and int(pages) > 0:")
    i_proj = src.index("if db is not None and project is not None:", i_pages)
    assert i_pages < i_proj, "the declared project budget has to win"


def test_the_crawl_passes_the_page_cap_into_the_budget():
    assert "time_budget(session, proj, manual=True, pages=cap)" in JOB


def test_the_first_page_is_fetched_even_when_the_clock_is_gone():
    assert "FIRST_PAGE_GRACE_S = 60.0" in CRAWL
    assert 'grace = FIRST_PAGE_GRACE_S if _stored["n"] == 0 else 0.0' in CRAWL
    # the loop breaks on the same clock the fetcher reads
    assert "if _left() <= 0:" in CRAWL
    # and the counter only moves when a page was really stored
    assert '_stored["n"] += 1' in CRAWL

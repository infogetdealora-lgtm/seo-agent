"""A budget this code sized must not throttle the crawl; a declared one must.

Measured 2026-12-10 on the live build: project 21 (6 pages, no declared budget)
ended 0 of 6 pages twice. `time_budget` sized 120 s for 6 pages, `apply_pace`
then turned that into 6/120 = 0.05 rps, so robots.txt plus up to 20 sitemaps
were fetched one request every 20 s — 420 s of discovery before page one, with
a 120 s page budget. The page loop then found the budget gone and stored
nothing. Project 20 must keep its own declared pace: couponatkom's WAF answers
403 to anything that looks like a burst (parent, 2026-12-08).
"""
import pathlib

from app.core.crawler.crawl import apply_pace

ROOT = pathlib.Path(__file__).resolve().parents[1]
CRAWL = (ROOT / "app/core/crawler/crawl.py").read_text(encoding="utf-8")
CAP = (ROOT / "app/core/crawler/cap.py").read_text(encoding="utf-8")


def test_a_synthesized_budget_does_not_throttle_a_small_project():
    rps, workers = apply_pace(6, 0, 2.0, 2)
    assert rps == 2.0
    assert workers == 2


def test_a_declared_budget_keeps_its_pace_and_one_worker():
    rps, workers = apply_pace(40, 900, 2.0, 2)
    assert abs(rps - 40 / 900) < 1e-9
    assert workers == 1, "an interval of 22 s per request is serial by definition"


def test_the_declared_budget_is_read_from_the_project_only():
    assert "def declared_budget" in CAP
    i = CAP.index("def declared_budget")
    body = CAP[i:i + 900]
    assert "time_budget_s" in body
    assert "PER_PAGE_BUDGET_S" not in body, "a synthesized budget must not count as declared"


def test_the_crawl_resolves_the_pace_budget_itself():
    assert "pace_budget_s" in CRAWL
    i = CRAWL.index("def _run_crawl_inner")
    body = CRAWL[i:i + 3000]
    assert "declared_budget(db, project)" in body
    assert "apply_pace(pace_pages or max_pages, pace_budget_s or 0," in body


def test_a_chunk_does_not_slow_the_pace():
    """The chunk is how many pages one job fetches, never the pace's basis.

    Run 78 (2026-12-12): a 40-page scan cut into tens gave apply_pace(10, 900)
    — one request every 90 s — so the first chunk alone spent the 900 s budget
    and the scan closed at 10 of 40. The pace must stay 40/900 whatever the
    chunk is.
    """
    rps_full, _ = apply_pace(40, 900, 2.0, 2)
    assert "pace_pages=cap" in (ROOT / "app/core/crawler/job.py").read_text(encoding="utf-8")
    assert abs(rps_full - 40 / 900) < 1e-9
    assert abs(apply_pace(10, 900, 2.0, 2)[0] - 10 / 900) < 1e-9, \
        "this is exactly the bug: the chunk size must not reach apply_pace"


def test_discovery_is_bounded_before_page_one():
    i = CRAWL.index("_sm_cap_s")
    body = CRAWL[i:i + 700]
    assert "min(45.0, max(10.0" in body
    assert "_sm_deadline" in body
    assert "break" in body


def test_the_page_budget_starts_after_discovery():
    """A declared budget that fits its pages exactly must still finish.

    Project 21, run 68 (2026-12-10): declared budget 240s, 6 pages at the
    project's pace of 40s each = 240s, and discovery spent 41.4s of it before
    page one. The page clock now starts when discovery ends.
    """
    i = CRAWL.index("t_pages = dt.datetime.utcnow()")
    j = CRAWL.index("def _left()")
    assert i < j
    k = CRAWL.index("(dt.datetime.utcnow() - t_pages).total_seconds()")
    assert k > j

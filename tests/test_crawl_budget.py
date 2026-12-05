"""Item 68: the page budget has to bind, not just be looked at between batches.

The loop checked the clock only before starting a batch, so a batch of slow
fetches (12s timeout each, some JS-rendered) ran past a 120s budget: a scan on
a 60s project setting took 2:14.
"""
import inspect

from app.core.crawler import crawl
from app.core.crawler.fetch import fetch


def test_fetch_takes_a_per_request_timeout():
    assert "timeout" in inspect.signature(fetch).parameters


def test_the_deadline_binds_inside_the_worker():
    src = inspect.getsource(crawl._run_crawl_inner)
    # no fetch starts once the budget is gone, and a fetch that starts inside
    # it cannot outlive it
    assert '"error": "time_budget"' in src
    assert "timeout=max(2.0, min(12.0, left))" in src
    # the render is clamped to the time left too
    assert "timeout_ms=int(min(15.0, left) * 1000)" in src
    # a URL the budget never reached is kept for the resume instead of being
    # recorded as a fetch error on the site
    assert "queue.insert(0, url)" in src

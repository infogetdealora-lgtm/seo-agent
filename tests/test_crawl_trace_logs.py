"""A stuck scan must leave a trace on the host's log screen.

Measured 2026-12-10: project 21 sat at 0 of 6 pages with a live lease twice
(run 63 for 13 minutes, run 64 after the pace fix) and the worker log held
nothing but uvicorn access lines, so there was no way to tell a hung fetch from
a wait on the crawl slot. The crawler's loggers are app.core.crawler.*, which
no handler was configured for.
"""
import pathlib

ROOT = pathlib.Path(__file__).resolve().parents[1]
MAIN = (ROOT / "app/main.py").read_text(encoding="utf-8")
CRAWL = (ROOT / "app/core/crawler/crawl.py").read_text(encoding="utf-8")
JOB = (ROOT / "app/core/crawler/job.py").read_text(encoding="utf-8")


def test_the_app_logger_tree_reaches_the_host_log():
    i = MAIN.index('_logging.getLogger("app")')
    body = MAIN[i:i + 500]
    assert "StreamHandler" in body
    assert "_app_log.setLevel(_logging.INFO)" in body


def test_the_crawl_announces_its_pace_and_its_pages():
    assert 'log.info("run %s: crawl start' in CRAWL
    assert "rps=%.4f workers=%s" in CRAWL
    assert 'log.info("run %s: discovery done' in CRAWL
    # sm_list is bound inside a branch: a log line above it killed run 65
    # outright ("cannot access local variable 'sm_list'")
    i = CRAWL.index('log.info("run %s: discovery done')
    j = CRAWL.index("sm_list = sitemaps_from_robots")
    assert j < i, "the discovery log must sit after sm_list is bound"
    assert 'log.info("run %s: committed pages=%s' in CRAWL


def test_waiting_for_the_crawl_slot_is_logged():
    i = JOB.index("crawl slot busy")
    assert "retrying in 5s" in JOB[i:i + 200]

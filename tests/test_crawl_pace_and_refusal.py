"""The crawl keeps the project's own pace, and stops when the site says no.

Dr Ahmed's rule (parent, 2026-12-08): project 20 runs 40 pages / 600 s — one
request every 15 s — and that is a promise to the site, not to be raised. A 403
or 429 from the site stops the crawl at once and leaves one clear issue
«الموقع رفض الزحف» instead of a page-by-page pile of refusals.
"""
import os

os.environ.setdefault("DATABASE_URL", "sqlite:////tmp/test_crawl_pace.db")
os.environ.setdefault("SECRET_KEY", "test-secret-key")
from app.core.crawler.crawl import apply_pace, refused_by_site  # noqa: E402


def test_the_project_pace_wins_over_the_default_rate():
    # 40 pages / 600 s = 0.0667 pages per second; the default rps is 2.0
    rps, workers = apply_pace(40, 600, 2.0, 2)
    assert round(rps, 4) == round(40 / 600, 4)
    assert workers == 1  # nothing to parallelise at 15 s a page


def test_the_crawl_never_outruns_the_project_pace():
    # 500 pages / 600 s is still faster than 2 per second, so the pace wins
    rps, workers = apply_pace(500, 600, 2.0, 2)
    assert round(rps, 4) == round(500 / 600, 4) and workers == 2


def test_a_bigger_budget_keeps_the_configured_rate():
    rps, workers = apply_pace(5000, 600, 2.0, 2)   # 8.3/s allowed, rps 2.0
    assert rps == 2.0 and workers == 2


def test_a_slow_rate_forces_one_worker():
    rps, workers = apply_pace(0, 0, 0.1, 4)   # no limits given
    assert rps == 0.1 and workers == 1


def test_refusal_is_403_or_429_only():
    assert refused_by_site({"status": 403})
    assert refused_by_site({"status": 429})
    assert not refused_by_site({"status": 404})
    assert not refused_by_site({"status": 200})
    # a local error (timeout, unsafe_url) is not the site refusing us
    assert not refused_by_site({"status": None, "error": "time_budget"})
    assert not refused_by_site({"status": 403, "error": "timeout"})


def test_crawl_refused_is_registered_in_both_languages():
    from app.core.audit import checks  # noqa: F401
    from app.core.audit.base import REGISTRY
    c = REGISTRY["crawl_refused"]
    assert c.severity == "critical"
    assert "رفض الزحف" in c.title_ar and c.title_en
    assert c.explain_ar and c.explain_en and c.fix_ar and c.fix_en

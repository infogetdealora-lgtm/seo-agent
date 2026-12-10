"""Plan B: a running crawl advances on ordinary inbound traffic.

Render Free sleeps the service without requests, and the crawl thread dies
with it. The auto-tick turns every visit into one short slice of the crawl:
a few pages, the frontier saved, the thread gone before the sleep can catch it.
"""
import os

os.environ["DATABASE_URL"] = "sqlite:////tmp/autotick.db"
os.environ.setdefault("ENCRYPTION_KEY", "3rZ8kM0aWQ2yTn5vBc1xLp7dHs4jFg6uKe9oRi2tYq8=")
os.environ["CRAWL_AUTOTICK_ENABLED"] = "1"
os.environ["CRAWL_TICK_COOLDOWN_S"] = "60"

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402


@pytest.fixture()
def auto(monkeypatch):
    from app.core.crawler import autotick
    from app.config import get_settings

    autotick.reset_for_tests()
    monkeypatch.setattr(get_settings(), "crawl_autotick_enabled", True, raising=False)
    monkeypatch.setattr(get_settings(), "crawl_tick_cooldown_s", 60.0, raising=False)
    monkeypatch.setattr(get_settings(), "crawl_tick_pages", 8, raising=False)
    yield autotick
    autotick.reset_for_tests()


def test_one_kick_starts_one_thread(auto, monkeypatch):
    started = []
    monkeypatch.setattr(auto, "_run_once", lambda: started.append(1))
    assert auto.kick() is True
    assert len(started) == 1


def test_a_second_kick_inside_the_cooldown_does_nothing(auto, monkeypatch):
    monkeypatch.setattr(auto, "_run_once", lambda: None)
    assert auto.kick() is True
    assert auto.kick() is False


def test_no_second_tick_while_one_is_in_flight(auto, monkeypatch):
    monkeypatch.setattr(auto, "_run_once", lambda: None)
    assert auto.kick() is True
    auto._IN_FLIGHT = True  # a tick is still running
    auto._LAST_START = 0.0  # cooldown would allow it
    assert auto.kick() is False


def test_switched_off_starts_nothing(auto, monkeypatch):
    from app.config import get_settings
    monkeypatch.setattr(get_settings(), "crawl_autotick_enabled", False, raising=False)
    assert auto.kick() is False


def test_the_cooldown_has_a_floor(monkeypatch):
    from app.core.crawler import autotick
    from app.config import get_settings
    monkeypatch.setattr(get_settings(), "crawl_tick_cooldown_s", 0, raising=False)
    assert autotick.cooldown_s() >= 10.0


def test_a_request_kicks_the_tick(monkeypatch):
    from app.main import app
    from app.core.crawler import autotick
    calls = []
    monkeypatch.setattr(autotick, "kick", lambda: calls.append(1))
    c = TestClient(app)
    c.get("/health")
    assert calls, "an inbound request must ask for a tick"


def test_a_busy_tick_reports_busy_instead_of_crawling():
    from app.core.crawler import tick
    held = tick.TICK_LOCK.acquire(blocking=False)
    assert held
    try:
        out = tick.tick_once(db=None, pages=8)
        assert out["busy"] is True and out["processed"] == 0
    finally:
        tick.TICK_LOCK.release()


def test_the_tick_is_capped_to_ten_pages():
    from app.core.crawler import tick
    assert tick.MAX_PAGES_PER_TICK == 10


def test_a_bad_cooldown_value_still_yields_a_floor(monkeypatch):
    from app.core.crawler import autotick
    from app.config import get_settings
    monkeypatch.setattr(get_settings(), "crawl_tick_cooldown_s", "abc", raising=False)
    assert autotick.cooldown_s() >= 10.0


def test_the_tick_summary_reaches_stdout(capfd, auto, monkeypatch):
    """Render's log stream never showed our INFO lines, so a tick was
    invisible in production. The summary now goes to stdout as one line."""
    from app.core.crawler import tick, autotick as at
    import app.db.session as _sess

    class _DB:
        def close(self):
            pass

    monkeypatch.setattr(_sess, "SessionLocal", lambda: _DB())
    monkeypatch.setattr(tick, "tick_once",
                        lambda db, pages=8: {"processed": 8, "remaining": 12,
                                             "done": False, "run_id": 56})
    at._run_once()
    out = capfd.readouterr().out
    assert "AUTOTICK" in out
    assert '"processed": 8' in out and '"run_id": 56' in out


def test_the_tech_summary_cache_follows_a_rerun(monkeypatch):
    """A resume reuses the crawl row and its id, so a cache keyed on the id
    alone served an old summary - date included - for a scan that had just
    finished (parent, 2026-12-10)."""
    import datetime as dt
    from app.web import routes_gsc as rg

    rg._TECH_CACHE.clear()
    calls = []

    class _Run:
        id = 56
        finished_at = dt.datetime(2026, 12, 8, 5, 21)
        pages_count = 40

    class _DB:
        def query(self, *a, **k):
            raise AssertionError("a cache hit must not reach the database")

    # seed the cache for the old stamp, then change the stamp: the second call
    # must miss the cache and go to the database
    run = _Run()
    rg._TECH_CACHE[(1, 56, "ar", run.finished_at)] = {"pages": 40, "scan_at": "old"}
    run.finished_at = dt.datetime(2026, 12, 10, 11, 48)
    try:
        rg._technical_summary(_DB(), 1, "ar", run=run)
    except AssertionError:
        calls.append("db")
    assert calls, "the new finished_at must not reuse the old summary"

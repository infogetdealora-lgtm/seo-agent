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


def test_the_tick_steps_back_when_the_worker_owns_the_scans(monkeypatch):
    """CRAWL_RUNNER=worker is the production setting: the separate worker
    service claims the rows. A tick in the web process would audit the same
    run twice on one small instance, so it declines."""
    from app.core.crawler import tick
    from app.config import get_settings
    monkeypatch.setattr(get_settings(), "crawl_runner", "worker", raising=False)
    out = tick.tick_once(db=None, pages=8)
    assert out["skipped"] is True and out["owner"] == "worker"

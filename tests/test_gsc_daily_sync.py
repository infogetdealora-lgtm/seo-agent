"""The daily GSC sync must record what it did, and silence must be visible.

2026-12-13: the 06:00 cron synced the data (the window moved to 2026-12-12) but
the card still read «آخر مزامنة 2026-12-12 04:16 UTC» — because sync_all called
sync_project, which stamps nothing on the connection, and swallowed every
exception. A failing morning looked exactly like a healthy one.
"""
import json
import pathlib

ROOT = pathlib.Path(__file__).resolve().parents[1]
MAIN = (ROOT / "app/main.py").read_text(encoding="utf-8")
ROUTES = (ROOT / "app/web/routes_gsc.py").read_text(encoding="utf-8")
TEMPLATE = (ROOT / "app/web/templates/connections.html").read_text(encoding="utf-8")
CONN = (ROOT / "app/core/gsc/conn.py").read_text(encoding="utf-8")


def test_the_daily_job_records_the_attempt():
    i = MAIN.index("def sync_all():")
    body = MAIN[i:i + 1800]
    assert "attempt_sync(session, project.id)" in body
    assert "sync_project(session, project, conn)" not in body, \
        "sync_project records nothing, so a failed morning is silent"
    assert "_app_log.warning" in body, "a failed sync must leave a log line"


def test_a_missed_morning_heals_without_a_restart():
    assert 'sched.add_job(catch_up_sync, "interval", minutes=30' in MAIN
    assert "CATCHUP_AFTER_HOURS = 22" in CONN


def test_the_card_shows_a_late_sync():
    assert "STALE_SYNC_HOURS = 26" in ROUTES
    assert 'card["sync_stale"]' in ROUTES
    assert "conn.gsc.sync_stale" in TEMPLATE
    for lang in ("ar", "en"):
        d = json.loads((ROOT / f"app/locales/{lang}.json").read_text(encoding="utf-8"))
        assert d.get("conn.gsc.sync_stale")

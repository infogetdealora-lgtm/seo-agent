"""A scan's clock and its counter must tell the truth about the same thing.

Live run 45 read «45 من 68 فحص اشتغل · 23 اتخطى» and nobody could tell whether
the checks did not apply or the scan was too slow to reach them (Fathi, item
76, 2026-12-05). The manual ceiling was 120s for 51 text checks, so 23 of them
never ran.

Two changes are proved here: a manual scan gets the same 240s ceiling as the
scheduled one, and a check the clock stopped is counted and labelled apart from
a check that simply did not apply.
"""
import pathlib

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app import i18n
from app.config import get_settings
from app.core import progress as pg
from app.core.audit.base import REGISTRY
from app.db.models import Base, CrawlRun, Project

ROOT = pathlib.Path(__file__).resolve().parents[1]
_NEXT = [880000]


def _run(ids=("a", "b", "c")):
    _NEXT[0] += 1
    pg.init_run(_NEXT[0], [(i, i, i) for i in ids])
    return _NEXT[0]


def test_a_manual_scan_gets_the_scheduled_ceiling():
    s = get_settings()
    assert s.audit_budget_s_manual == 450
    assert s.audit_budget_s_manual >= s.audit_budget_s


def test_a_check_the_clock_stopped_is_counted_apart_from_a_plain_skip():
    rid = _run()
    pg.check_done(rid, "a", 2)
    pg.check_skip_time(rid, "b", "audit budget")
    pg.check_skip(rid, "c", "no visual phase")
    snap = pg.snapshot(rid)
    assert snap["checks_done"] == 1
    assert snap["checks_skipped_time"] == 1
    assert snap["checks_skipped"] == 1
    states = {c["id"]: c["state"] for c in snap["checks"]}
    assert states["b"] == "skipped_time" and states["c"] == "skipped"


def test_the_status_payload_carries_the_time_count():
    from app.web.routes import _live_payload
    rid = _run()
    pg.check_skip_time(rid, "a", "audit budget")
    out = _live_payload(pg.snapshot(rid), "ar")
    assert out["checks_skipped_time"] == 1
    assert out["checks_skipped"] == 0


def test_the_scan_page_says_time_and_not_just_skipped():
    html = (ROOT / "app/web/templates/project.html").read_text()
    assert "project.audit_progress_time' if run.error == '__audit_budget__'" in html
    assert "live.sum_time" in html
    assert "'skipped_time'" in html  # the checklist icon has its own state
    js = (ROOT / "app/web/static/scan-live.js").read_text()
    assert "sum_time" in js and "checks_skipped_time" in js


def test_both_languages_say_it_differently_from_a_plain_skip():
    for lang in ("ar", "en"):
        assert i18n.t("live.sum_time", lang) != "live.sum_time"
        assert i18n.t("project.audit_progress_time", lang) != "project.audit_progress_time"
    assert "الوقت" in i18n.t("live.sum_time", "ar")
    assert i18n.t("project.audit_progress_time", "ar") != i18n.t("project.audit_progress", "ar")


def test_a_scan_that_runs_out_of_clock_marks_its_checks_as_time_skips(monkeypatch):
    """The real runner, with a zero ceiling: every text check is a time skip,
    and the browser checks stay a plain skip because their phase never ran."""
    eng = create_engine("sqlite://", connect_args={"check_same_thread": False},
                        poolclass=StaticPool)
    Base.metadata.create_all(eng)
    db = sessionmaker(bind=eng)()
    p = Project(name="t", base_url="https://t.test")
    db.add(p)
    db.commit()
    run = CrawlRun(project_id=p.id, status="running", pages_count=0)
    db.add(run)
    db.commit()

    # 1ms, not 0: a zero budget means "no ceiling" and falls back to the default
    s = get_settings().model_copy(update={"audit_budget_s_manual": 0.001,
                                          "visual_audit": False})
    monkeypatch.setattr("app.core.audit.runner.get_settings", lambda: s)

    from app.core.audit.runner import run_audit
    from app.core.visual.checks import VISUAL_IDS
    pg.init_run(run.id, [(cid, cid, cid) for cid in REGISTRY])
    run_audit(db, run, "https://t.test", mode="manual")

    db.refresh(run)
    assert run.error == "__audit_budget__"
    text_ids = [c for c in REGISTRY if c not in VISUAL_IDS]
    # however many the 1ms let through, the rest are the clock's skips
    assert 0 < run.audit_skipped <= len(text_ids)
    states = {c["id"]: c["state"] for c in pg.snapshot(run.id)["checks"]}
    assert all(states[c] in ("done", "skipped_time") for c in text_ids)
    assert all(states[c] == "skipped_time" for c in text_ids if states[c] != "done")
    assert all(states[c] == "skipped" for c in VISUAL_IDS)


def test_the_screen_says_which_ceiling_and_keeps_browser_skips_apart():
    """6 text + 17 browser read as «23 بسبب الوقت» and looked like one give-up.

    The snapshot now carries the ceiling the audit ran under, and a browser
    check stopped by the visual allowance has its own state (Fathi, item 76,
    2026-12-05).
    """
    from app.core import progress as PG
    from app.web.routes import _live_payload

    PG.clear_run(9001)
    PG.init_run(9001, [("a", "أ", "a"), ("b", "ب", "b"), ("c", "ج", "c")])
    PG.budget(9001, 300)
    PG.check_skip_time(9001, "a", "audit budget")
    PG.check_skip_visual(9001, "b", "visual budget")
    PG.check_done(9001, "c", 2)

    snap = PG.snapshot(9001)
    assert snap["budget_s"] == 300
    assert snap["checks_skipped_time"] == 1
    assert snap["checks_skipped_visual"] == 1
    assert [c["state"] for c in snap["checks"]] == ["skipped_time", "skipped_visual", "done"]

    payload = _live_payload(snap, "ar")
    assert payload["budget_s"] == 300
    assert payload["checks_skipped_visual"] == 1
    assert payload["checks_skipped_time"] == 1
    PG.clear_run(9001)

"""Item 78: the live checklist must never walk backwards.

The checklist lives in this process's memory (app/core/progress.py), so every
restart emptied it and init_run rebuilt it all-pending. Measured live on run 42
(project 3) at 01:00 -> 01:05 -> 01:07: 35 checks done, then «68 pending · page
0/0», then climbing again from zero while the run row still said 1000 pages
(Fathi, 2026-12-06). The restart was the deploy at 01:07:59; the startup
auto-resume relaunched the run through job.py's audit branch, which calls
init_run on an empty store.

Two things are proved here: a restart restores the checklist from the run row,
and a resumed audit does not redo (or lose) what the interrupted attempt
already measured.
"""
import inspect
import json
import pathlib

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.config import get_settings
from app.core import progress as pg
from app.core.audit import runner
from app.core.audit.base import REGISTRY
from app.db.models import Base, CrawlRun, Issue, Page, Project

ROOT = pathlib.Path(__file__).resolve().parents[1]


def _db():
    eng = create_engine("sqlite://", connect_args={"check_same_thread": False},
                        poolclass=StaticPool)
    Base.metadata.create_all(eng)
    db = sessionmaker(bind=eng)()
    p = Project(name="t", base_url="https://t.test")
    db.add(p)
    db.commit()
    run = CrawlRun(project_id=p.id, status="running", pages_count=1)
    db.add(run)
    db.commit()
    db.add(Page(crawl_run_id=run.id, url="https://t.test/", status_code=200))
    db.commit()
    return db, run


def _init(run_id):
    """The path a restarted process takes: no memory, init_run from scratch."""
    pg.clear_run(run_id)
    pg.init_run(run_id, [(cid, c.title_ar, c.title_en) for cid, c in REGISTRY.items()])


def test_a_restart_keeps_the_checklist_and_the_page_count():
    rid = 9101
    pg.clear_run(rid)
    pg.init_run(rid, [("a", "أ", "a"), ("b", "ب", "b")])
    pg.crawl(rid, 40, 100)
    pg.check_done(rid, "a", 3)
    saved = json.loads(json.dumps(pg.snapshot(rid)))

    pg.clear_run(rid)  # the process restarted: the store is gone
    pg.init_run(rid, [("a", "أ", "a"), ("b", "ب", "b")])
    assert pg.snapshot(rid)["checks_done"] == 0  # the bug: everything pending

    assert pg.restore(rid, saved) is True
    snap = pg.snapshot(rid)
    assert snap["checks_done"] == 1
    assert [c["n"] for c in snap["checks"] if c["id"] == "a"] == [3]
    assert (snap["page_done"], snap["page_total"]) == (40, 100)
    pg.clear_run(rid)


def test_restore_never_moves_a_check_backwards():
    rid = 9102
    pg.clear_run(rid)
    pg.init_run(rid, [("a", "أ", "a"), ("b", "ب", "b")])
    pg.crawl(rid, 5, 9)
    pg.check_done(rid, "a", 1)
    pg.check_done(rid, "b", 1)
    older = {"stage": "audit", "page_done": 4, "page_total": 9,
             "checks": [{"id": "a", "state": "pending", "n": 0},
                        {"id": "b", "state": "skipped_time", "n": 0}]}
    assert pg.restore(rid, older) is True
    snap = pg.snapshot(rid)
    assert snap["checks_done"] == 2          # the further-along state wins
    assert snap["page_done"] == 5
    pg.clear_run(rid)


def test_a_finished_check_is_not_pushed_back_to_skipped():
    rid = 9103
    pg.clear_run(rid)
    pg.init_run(rid, [("a", "أ", "a")])
    pg.check_done(rid, "a", 2)
    pg.check_skip_visual(rid, "a", "visual budget")
    pg.check_skip_time(rid, "a", "audit budget")
    snap = pg.snapshot(rid)
    assert [c["state"] for c in snap["checks"]] == ["done"]
    assert snap["checks_done"] == 1 and snap["checks_skipped_time"] == 0
    pg.clear_run(rid)


def test_the_audit_does_not_redo_a_check_the_restart_already_measured(monkeypatch):
    db, run = _db()
    _init(run.id)
    pg.check_done(run.id, "title_missing", 0)
    run.live_checks = json.dumps(pg.snapshot(run.id), ensure_ascii=False)
    db.add(Issue(crawl_run_id=run.id, check_id="title_missing",
                 severity="high", details={"url": "https://t.test/"}))
    db.commit()

    _init(run.id)  # the restart: the row kept the checkpoint, the store did not

    calls = []
    check = REGISTRY["title_missing"]
    orig = check.run
    monkeypatch.setattr(check, "run", lambda ctx: calls.append(1) or orig(ctx))

    s = get_settings().model_copy(update={"audit_budget_s_manual": 0.001,
                                          "visual_audit": False})
    monkeypatch.setattr("app.core.audit.runner.get_settings", lambda: s)
    runner.run_audit(db, run, "https://t.test", mode="manual")

    assert calls == []  # measured before the restart: not run a second time
    snap = pg.snapshot(run.id)
    assert [c["state"] for c in snap["checks"] if c["id"] == "title_missing"] == ["done"]
    rows = (db.query(Issue)
            .filter(Issue.crawl_run_id == run.id, Issue.check_id == "title_missing")
            .all())
    assert len(rows) == 1 and rows[0].details["url"] == "https://t.test/"
    pg.clear_run(run.id)


def test_issues_are_written_per_check_and_replaced_not_stacked():
    db, run = _db()
    runner._write_issues(db, run.id, [{"check_id": "a", "severity": "high",
                                       "details": {}}])
    runner._write_issues(db, run.id, [{"check_id": "b", "severity": "low",
                                       "details": {}}])
    assert db.query(Issue).filter_by(crawl_run_id=run.id, check_id="a").count() == 1
    runner._write_issues(db, run.id, [{"check_id": "a", "severity": "high",
                                       "details": {}},
                                      {"check_id": "a", "severity": "high",
                                       "details": {}}])
    assert db.query(Issue).filter_by(crawl_run_id=run.id, check_id="a").count() == 2
    assert db.query(Issue).filter_by(crawl_run_id=run.id, check_id="b").count() == 1


def test_the_runner_checkpoints_and_the_resume_paths_restore():
    src = inspect.getsource(runner.run_audit)
    assert "_save_checkpoint" in src
    done_at = src.index("_pg.check_done(run.id, check.check_id, len(got))")
    assert "_save_checkpoint(db, run, _pg)" in src[done_at:]  # state saved after the mark
    assert "restore" in src and "saved_from" in src

    from app.core.crawler import crawl, job
    assert "_pg.restore(" in inspect.getsource(job._run_crawl_job)
    assert "_pg.restore(" in inspect.getsource(crawl._run_crawl_inner)
    assert "live_checks" in (ROOT / "app/main.py").read_text()  # additive migration

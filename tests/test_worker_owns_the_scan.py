"""With the worker runner, only the worker runs scans.

Measured 2026-12-10 on the live build (project 21, 6 pages):
  worker /health: loop_running true, jobs_run 0, last_job null, in_flight 1,
                  oldest_job 66 for 211 s
  worker log    : POST /wake 200, then nothing - no "claimed run 66"
  web log       : AUTOTICK {"run_id": 66, "skipped": true, "reason": "leased"}
The web's autotick claimed the row on an ordinary request and then crawled it
in-process; the worker only claims status='queued' rows, so the run belonged to
nobody. Every "0 of 6" scan today was this.
"""
import pathlib

from app.core.crawler import tick

ROOT = pathlib.Path(__file__).resolve().parents[1]
TICK = (ROOT / "app/core/crawler/tick.py").read_text(encoding="utf-8")
WORKER = (ROOT / "app/worker.py").read_text(encoding="utf-8")


def test_the_tick_refuses_when_the_worker_is_the_runner(monkeypatch):
    from app.config import get_settings
    s = get_settings()
    monkeypatch.setattr(s, "crawl_runner", "worker", raising=False)
    out = tick.tick_once(db=None, pages=8)
    assert out.get("skipped") is True
    assert out.get("reason") == "runner=worker"
    assert out.get("processed") == 0


def test_the_guard_sits_before_any_claim():
    i = TICK.index("runner=worker")
    claim = TICK.index("_claim_named(db, run_id)")
    assert i < claim, "the guard must run before the tick claims a row"


def test_the_worker_sweeps_orphaned_runs_before_claiming():
    i = WORKER.index("close_stalled as _cs")
    j = WORKER.index("ran = _run_one(owner)")
    assert i < j

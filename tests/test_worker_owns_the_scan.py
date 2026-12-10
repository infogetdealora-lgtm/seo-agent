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


def test_the_sweep_closes_a_claimed_row_too():
    """A row left 'claimed' by a dead tick is orphaned exactly like 'running'.

    Run 66 sat as claimed with a live lease: the worker only claims 'queued'
    rows, the web refuses to run them, and close_stalled looked at 'running'
    only - so nothing could ever close it.
    """
    i = TICK.index("def close_stalled")
    body = TICK[i:i + 2400]
    assert 'CrawlRun.status.in_(("running", "claimed"))' in body


def test_the_web_still_sweeps_when_the_worker_runs_scans():
    AUTO = (ROOT / "app/core/crawler/autotick.py").read_text(encoding="utf-8")
    i = AUTO.index("close_stalled(db)")
    j = AUTO.index("runner=worker")
    assert i < j, "the sweep must run before the runner guard returns"


def test_the_worker_process_installs_the_log_handler():
    """WARNING reached the host log through logging's last resort; INFO did not.

    Every "crawl start" / "committed pages" line was dropped in the worker
    process because only app/main.py installed a handler and the worker never
    imports main.
    """
    i = WORKER.index('for _name in ("zuhoor", "app")')
    body = WORKER[i:i + 500]
    assert "StreamHandler" in body
    assert "setLevel(logging.INFO)" in body
    assert "WORKER claimed run" in WORKER


def test_the_sweep_leaves_a_slow_live_crawl_alone():
    """Run 69 was closed __stalled__ at 18:17 and committed pages at 18:20.

    Its pace was one request every 40s and the site's 429s multiplied the
    throttle by 8, so a single fetch legitimately took ~320s. A live thread
    beats; only a quiet row is dead.
    """
    assert "QUIET_SECONDS" in TICK
    i = TICK.index("def close_stalled")
    body = TICK[i:i + 2600]
    assert "(now - beat).total_seconds() < QUIET_SECONDS" in body
    assert "continue" in body

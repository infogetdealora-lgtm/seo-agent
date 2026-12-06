"""Item 81: the guard has to see Chromium, and the browser phase must not be
relaunched into the same wall.

The 01:45 run on project 3 left the curve: 117.1MB at audit start, 212.0MB with
the 1000 pages loaded, 386.2MB when the text checks ended, 387.2MB as Chromium
opened its first page — and 13 seconds later Render reported `Instance failed:
vdvd9, ran out of memory (used over 512MB)`. Two things were wrong with the
first guard: it read this process's RSS while Chromium is a child process in the
same container, and it was set at 400MB, which left nothing for the browser.

Proved here: the guard reads the container total, the threshold is 300MB, the
audit lets go of the pages before the browser starts, and a run that died inside
the browser phase is closed as `__oom__` instead of being auto-resumed into
another kill.
"""
import datetime as dt
import inspect

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.core import memlog
from app.core.audit import runner as audit_runner
from app.core.visual import runner as visual_runner
from app.db.models import Base, CrawlRun, DebugError, Project


def _db():
    eng = create_engine("sqlite://", connect_args={"check_same_thread": False},
                        poolclass=StaticPool)
    Base.metadata.create_all(eng)
    return sessionmaker(bind=eng)()


def test_container_memory_is_read_from_the_cgroup(monkeypatch, tmp_path):
    stat = tmp_path / "memory.stat"
    stat.write_text("anon 367001600\nfile 1048576\n")
    monkeypatch.setattr(memlog, "_CGROUP_V2_STAT", str(stat))
    monkeypatch.setattr(memlog, "_CGROUP_V1_STAT", str(tmp_path / "missing"))
    assert memlog.container_mb() == 350.0


def test_container_memory_falls_back_to_cgroup_v1(monkeypatch, tmp_path):
    v1 = tmp_path / "v1.stat"
    v1.write_text("cache 0\ntotal_rss 104857600\n")
    monkeypatch.setattr(memlog, "_CGROUP_V2_STAT", str(tmp_path / "missing"))
    monkeypatch.setattr(memlog, "_CGROUP_V1_STAT", str(v1))
    assert memlog.container_mb() == 100.0


def test_no_cgroup_reads_as_unknown(monkeypatch, tmp_path):
    monkeypatch.setattr(memlog, "_CGROUP_V2_STAT", str(tmp_path / "missing"))
    monkeypatch.setattr(memlog, "_CGROUP_V1_STAT", str(tmp_path / "missing"))
    assert memlog.container_mb() is None


def test_the_guard_uses_the_container_total_not_just_this_process(monkeypatch):
    """Chromium's memory is the point: this process can read 100MB while the
    container is at 320MB and about to die."""
    monkeypatch.setattr(memlog, "rss_mb", lambda: 100.0)
    monkeypatch.setattr(memlog, "container_mb", lambda: 320.0)
    monkeypatch.setattr(memlog, "in_container", lambda: True)
    monkeypatch.setenv("RENDER", "true")  # the 512MB box
    assert memlog.current_mb() == 320.0
    assert visual_runner._rss_over(300) == (True, 320.0)


def test_current_mb_falls_back_to_this_process(monkeypatch):
    monkeypatch.setattr(memlog, "rss_mb", lambda: 111.5)
    monkeypatch.setattr(memlog, "container_mb", lambda: None)
    monkeypatch.setattr(memlog, "in_container", lambda: True)
    assert memlog.current_mb() == 111.5


def test_the_note_row_carries_both_numbers(monkeypatch):
    seen = []

    def fake_record(exc, *, where="", path="", method="", user="", extra=""):
        seen.append(extra)
        return 1

    monkeypatch.setattr("app.core.debuglog.record_error", fake_record)
    monkeypatch.setattr(memlog, "rss_mb", lambda: 117.1)
    monkeypatch.setattr(memlog, "container_mb", lambda: 130.4)
    memlog.note("audit start", "run=42")
    assert "rss_mb=117.1" in seen[0] and "cg_mb=130.4" in seen[0]
    assert "run=42" in seen[0]


def test_the_audit_releases_the_pages_before_the_browser():
    src = inspect.getsource(audit_runner.run_audit)
    # only the pages the browser renders cross over
    assert "_vrunner._pages_to_render(ctx.pages, cap)" in src
    assert "gc_now()" in src
    # and all of that happens before the browser phase is announced
    assert src.index("gc_now()") < src.index('_mem.note("visual start"')
    # the row still reports the real page count, not the handful kept
    assert "pages={_n_pages}" in src


def test_died_in_visual_needs_a_visual_start_without_an_audit_end():
    from app.core.crawler.autoresume import died_in_visual
    db = _db()
    run = CrawlRun(project_id=1, status="failed", pages_count=1000,
                   error="__interrupted__")
    db.add(run)
    db.commit()
    for tag in ("audit start", "audit pages loaded", "audit text done",
                "visual start", "visual run"):
        db.add(DebugError(where="memory", path=tag, extra=f"rss_mb=1 run={run.id}"))
    db.commit()
    assert died_in_visual(db, run.id) is True
    db.add(DebugError(where="memory", path="audit end", extra=f"rss_mb=1 run={run.id}"))
    db.commit()
    assert died_in_visual(db, run.id) is False


def _factory():
    eng = create_engine("sqlite://", connect_args={"check_same_thread": False},
                        poolclass=StaticPool)
    Base.metadata.create_all(eng)
    return sessionmaker(bind=eng)


def test_a_run_killed_in_the_browser_is_closed_as_oom_not_resumed(monkeypatch):
    from app.core.crawler import autoresume
    Factory = _factory()
    db = Factory()
    p = Project(name="t", base_url="https://t.test")
    db.add(p)
    db.commit()
    run = CrawlRun(project_id=p.id, status="running", pages_count=1000,
                   error=None)
    db.add(run)
    db.commit()
    rid = run.id
    for tag in ("audit start", "audit pages loaded", "audit text done",
                "visual start", "visual run"):
        db.add(DebugError(where="memory", path=tag, extra=f"rss_mb=387.2 run={rid}"))
    db.commit()
    db.close()

    launched = []
    monkeypatch.setattr("app.core.crawler.job.launch_crawl_thread",
                        lambda *a, **k: launched.append(a))

    resumed = autoresume.resume_interrupted_runs(Factory)
    assert resumed == []
    assert launched == []
    check = Factory()
    row = check.get(CrawlRun, rid)
    assert row.status == "failed" and row.error == "__oom__"
    assert row.resume_count in (None, 0)
    check.close()


def test_an_ordinary_interrupted_run_is_still_resumed(monkeypatch):
    from app.core.crawler import autoresume
    Factory = _factory()
    db = Factory()
    p = Project(name="t", base_url="https://t.test")
    db.add(p)
    db.commit()
    run = CrawlRun(project_id=p.id, status="failed", pages_count=132,
                   error="__interrupted__", finished_at=dt.datetime.utcnow())
    db.add(run)
    db.commit()
    rid = run.id
    for tag in ("audit start", "audit pages loaded"):
        db.add(DebugError(where="memory", path=tag, extra=f"rss_mb=120.0 run={rid}"))
    db.commit()
    db.close()

    launched = []
    monkeypatch.setattr("app.core.crawler.job.launch_crawl_thread",
                        lambda *a, **k: launched.append(a))

    resumed = autoresume.resume_interrupted_runs(Factory)
    assert resumed == [rid]
    assert len(launched) == 1


def test_the_guard_runs_before_the_browser_launches():
    """Run 45 died inside `browser.launch()` at 461MB: the per-page guard never
    ran. The check has to be before the browser, not before the first page."""
    from app.core.visual import runner as v
    src = inspect.getsource(v.run_visual_audit)
    assert "_rss_over(" in src
    assert src.index("_rss_over(") < src.index("return _render(")
    # the ceiling is the one the parent computed for the child (item 88), and
    # the in-process 300MB guard is only the default
    assert "guard_mb or MEM_GUARD_MB" in src


def test_a_phase_over_the_guard_never_launches_the_browser(monkeypatch):
    from app.core.visual import runner as v
    monkeypatch.setattr("app.core.memlog.current_mb", lambda: 461.0)
    monkeypatch.setenv("RENDER", "true")  # the 512MB box
    monkeypatch.setattr("app.core.debuglog.record_error", lambda *a, **k: 1)
    launched = []
    monkeypatch.setattr(v, "_render", lambda *a, **k: launched.append(1))

    class P:
        id = 1
        url = "https://t.test/"

    assert v.run_visual_audit([P()], max_pages=1) is None  # None = nothing measured
    assert launched == []


def test_the_audit_releases_its_results_at_the_end():
    src = inspect.getsource(audit_runner.run_audit)
    assert "_run_cache" in src and "found.clear()" in src
    assert src.index("found.clear()") > src.index('_mem.note("audit end"')


def test_an_audit_over_the_start_ceiling_refuses_to_start(monkeypatch):
    """A second audit in the same process starts near the ceiling; refusing is
    the only way it does not walk into the kill."""
    db = _db()
    p = Project(name="t", base_url="https://t.test")
    db.add(p)
    db.commit()
    run = CrawlRun(project_id=p.id, status="running", pages_count=1000)
    db.add(run)
    db.commit()
    rid = run.id
    monkeypatch.setattr("app.core.memlog.current_mb", lambda: 438.3)
    monkeypatch.setenv("RENDER", "true")  # the 512MB box
    monkeypatch.setattr("app.core.debuglog.record_error", lambda *a, **k: 1)
    assert audit_runner.run_audit(db, run, "https://t.test", mode="manual") == 0
    row = db.get(CrawlRun, rid)
    assert row.status == "failed" and row.error == "__needs_restart__"

"""The memory caps only apply to a small container.

The 300MB browser cap and the 350MB audit-start cap were measured on the 512MB
Render instance. On the GitHub runner the same numbers refused an audit that had
gigabytes free, and six tests failed there while passing locally (CI run
47590027386, 2026-12-06). A cap is a fact about the box, so the box has to say
what it is: memory.max. No limit readable keeps the cap, because that is the
Render case.
"""
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.core import memlog
from app.core.audit import runner as audit_runner
from app.core.visual import runner as visual_runner
from app.db.models import Base, CrawlRun, Project

MB = 1024 * 1024


def _limit_file(tmp_path, value):
    f = tmp_path / "memory.max"
    f.write_text(value)
    return str(f)


def _only_v2(monkeypatch, tmp_path, value):
    monkeypatch.setattr(memlog, "_CGROUP_V2_MAX", _limit_file(tmp_path, value))
    monkeypatch.setattr(memlog, "_CGROUP_V1_MAX", str(tmp_path / "missing"))


def test_a_512mb_container_reports_its_limit(monkeypatch, tmp_path):
    _only_v2(monkeypatch, tmp_path, str(512 * MB))
    assert memlog.limit_mb() == 512.0


def test_an_unlimited_cgroup_is_no_limit(monkeypatch, tmp_path):
    _only_v2(monkeypatch, tmp_path, "max")
    assert memlog.limit_mb() is None


def test_the_v1_sentinel_is_no_limit(monkeypatch, tmp_path):
    monkeypatch.setattr(memlog, "_CGROUP_V2_MAX", str(tmp_path / "missing"))
    monkeypatch.setattr(memlog, "_CGROUP_V1_MAX",
                        _limit_file(tmp_path, str(1 << 62)))
    assert memlog.limit_mb() is None


def test_the_v1_file_is_read_when_v2_is_absent(monkeypatch, tmp_path):
    monkeypatch.setattr(memlog, "_CGROUP_V2_MAX", str(tmp_path / "missing"))
    monkeypatch.setattr(memlog, "_CGROUP_V1_MAX",
                        _limit_file(tmp_path, str(2 * 1024 * MB)))
    assert memlog.limit_mb() == 2048.0


def test_the_cap_applies_on_the_512mb_box(monkeypatch, tmp_path):
    _only_v2(monkeypatch, tmp_path, str(512 * MB))
    monkeypatch.setattr(memlog, "in_container", lambda: True)
    assert memlog.guard_cap(300.0) == 300.0
    assert memlog.guard_cap(audit_runner.AUDIT_START_MAX_MB) == 350.0


def test_the_cap_is_off_on_a_big_machine(monkeypatch, tmp_path):
    _only_v2(monkeypatch, tmp_path, str(7168 * MB))
    monkeypatch.setattr(memlog, "in_container", lambda: True)
    assert memlog.guard_cap(300.0) is None


def test_no_readable_limit_keeps_the_cap_inside_a_container(monkeypatch, tmp_path):
    """Render does not expose memory.max; the guard has to stay armed there."""
    monkeypatch.setattr(memlog, "_CGROUP_V2_MAX", str(tmp_path / "missing"))
    monkeypatch.setattr(memlog, "_CGROUP_V1_MAX", str(tmp_path / "missing"))
    monkeypatch.setattr(memlog, "in_container", lambda: True)
    assert memlog.guard_cap(300.0) == 300.0


def test_a_bare_machine_has_no_cap(monkeypatch, tmp_path):
    """The GitHub runner: root cgroup, no memory.max, 7GB free - and the 350MB
    cap refused an audit (run 47590548576, 2026-12-06)."""
    monkeypatch.setattr(memlog, "_CGROUP_V2_MAX", str(tmp_path / "missing"))
    monkeypatch.setattr(memlog, "_CGROUP_V1_MAX", str(tmp_path / "missing"))
    monkeypatch.setattr(memlog, "in_container", lambda: False)
    assert memlog.guard_cap(300.0) is None
    assert memlog.guard_cap(audit_runner.AUDIT_START_MAX_MB) is None


def test_the_refusal_decision_is_the_cap_and_the_number():
    assert audit_runner.refuses_to_start(438.3, 350.0) is True
    assert audit_runner.refuses_to_start(243.0, 350.0) is False
    assert audit_runner.refuses_to_start(438.3, None) is False   # no cap, no refusal
    assert audit_runner.refuses_to_start(None, 350.0) is False   # unmeasurable


def _db():
    eng = create_engine("sqlite://", connect_args={"check_same_thread": False},
                        poolclass=StaticPool)
    Base.metadata.create_all(eng)
    return sessionmaker(bind=eng)()


def test_a_big_machine_does_not_refuse_the_audit(monkeypatch, tmp_path):
    """The exact CI failure: 438MB used, 7GB limit, and the audit gave up."""
    db = _db()
    p = Project(name="t", base_url="https://t.test")
    db.add(p)
    db.commit()
    run = CrawlRun(project_id=p.id, status="running", pages_count=0)
    db.add(run)
    db.commit()
    rid = run.id
    _only_v2(monkeypatch, tmp_path, str(7168 * MB))
    monkeypatch.setattr(memlog, "in_container", lambda: True)
    monkeypatch.setattr(memlog, "current_mb", lambda: 438.3)
    monkeypatch.setattr("app.core.debuglog.record_error", lambda *a, **k: 1)
    audit_runner.run_audit(db, run, "https://t.test", mode="manual")
    row = db.get(CrawlRun, rid)
    assert row.error != "__needs_restart__"


def test_the_browser_guard_is_off_on_a_big_machine(monkeypatch, tmp_path):
    _only_v2(monkeypatch, tmp_path, str(7168 * MB))
    monkeypatch.setattr(memlog, "current_mb", lambda: 461.0)
    over, mb = visual_runner._rss_over(visual_runner.MEM_GUARD_MB)
    assert (over, mb) == (False, 461.0)


def test_the_browser_guard_still_stops_on_the_512mb_box(monkeypatch, tmp_path):
    _only_v2(monkeypatch, tmp_path, str(512 * MB))
    monkeypatch.setattr(memlog, "in_container", lambda: True)
    monkeypatch.setattr(memlog, "current_mb", lambda: 331.8)
    over, mb = visual_runner._rss_over(visual_runner.MEM_GUARD_MB)
    assert over is True and mb == 331.8


# --- whose memory is it anyway ----------------------------------------------

def _cgroup_file(tmp_path, content):
    f = tmp_path / "cgroup"
    f.write_text(content)
    return str(f)


def test_the_root_cgroup_is_the_whole_machine(monkeypatch, tmp_path):
    """A GitHub runner runs the job in "0::/": `anon` there is not our memory."""
    monkeypatch.setattr(memlog, "_PROC_CGROUP", _cgroup_file(tmp_path, "0::/\n"))
    assert memlog.in_container() is False


def test_our_own_cgroup_is_a_container(monkeypatch, tmp_path):
    monkeypatch.setattr(memlog, "_PROC_CGROUP",
                        _cgroup_file(tmp_path, "0::/docker/2f1a9c\n"))
    assert memlog.in_container() is True


def test_a_v1_cgroup_line_is_read_too(monkeypatch, tmp_path):
    monkeypatch.setattr(memlog, "_PROC_CGROUP", _cgroup_file(
        tmp_path, "12:memory:/docker/abc\n0::/\n"))
    assert memlog.in_container() is True


def test_the_root_cgroup_falls_back_to_this_process(monkeypatch, tmp_path):
    monkeypatch.setattr(memlog, "_PROC_CGROUP", _cgroup_file(tmp_path, "0::/\n"))
    monkeypatch.setattr(memlog, "rss_mb", lambda: 111.5)
    monkeypatch.setattr(memlog, "container_mb", lambda: 438.3)  # other people's
    assert memlog.current_mb() == 111.5


def test_a_real_container_still_reports_the_container_total(monkeypatch, tmp_path):
    monkeypatch.setattr(memlog, "_PROC_CGROUP",
                        _cgroup_file(tmp_path, "0::/docker/2f1a9c\n"))
    monkeypatch.setattr(memlog, "rss_mb", lambda: 100.0)
    monkeypatch.setattr(memlog, "container_mb", lambda: 320.0)
    assert memlog.current_mb() == 320.0

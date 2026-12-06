"""A stopped browser phase has to say why (items 85 and 86).

Run 45 reached the visual phase at 02:18:56 and then had no "audit end" line and
no reason: the phase stopped and nothing recorded it. Two outcomes now leave a
marker in run.error and a row in the error log - the guard cutting the phase,
and an exception escaping it - so the next run of this shape is diagnosable from
the app alone.
"""
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.audit import runner as audit_runner
from app.db.models import Base, CrawlRun, DebugError, Project


def _db():
    eng = create_engine("sqlite://", connect_args={"check_same_thread": False},
                        poolclass=StaticPool)
    Base.metadata.create_all(eng)
    return sessionmaker(bind=eng)()


def _run(db):
    p = Project(name="t", base_url="https://t.test")
    db.add(p)
    db.commit()
    run = CrawlRun(project_id=p.id, status="running", pages_count=1)
    db.add(run)
    db.commit()
    return run


def test_the_guard_marker_says_the_guard_cut_it(monkeypatch):
    db = _db()
    run = _run(db)
    rows = []
    monkeypatch.setattr("app.core.debuglog.record_error",
                        lambda exc, **k: rows.append((str(exc), k)) or 1)
    audit_runner._mark_visual_stop(db, run, "__visual_guard__", "mb=331.8 guard=300.0")
    db.refresh(run)
    assert run.error == "__visual_guard__"
    assert rows and rows[0][0] == "__visual_guard__"
    assert rows[0][1]["where"] == "audit_visual"
    assert "331.8" in rows[0][1]["extra"]


def test_the_failure_marker_keeps_the_exception(monkeypatch):
    db = _db()
    run = _run(db)
    rows = []
    monkeypatch.setattr("app.core.debuglog.record_error",
                        lambda exc, **k: rows.append((str(exc), k)) or 1)
    audit_runner._mark_visual_stop(db, run, "__visual_failed__",
                                   "TimeoutError: browser never answered")
    db.refresh(run)
    assert run.error == "__visual_failed__"
    assert "TimeoutError" in rows[0][1]["extra"]


def test_a_real_error_is_not_overwritten(monkeypatch):
    """An error that already says something specific wins over the marker."""
    db = _db()
    run = _run(db)
    run.error = "__oom__"
    db.commit()
    monkeypatch.setattr("app.core.debuglog.record_error", lambda *a, **k: 1)
    audit_runner._mark_visual_stop(db, run, "__visual_guard__", "mb=400")
    db.refresh(run)
    assert run.error == "__oom__"


def test_the_phase_marks_a_guard_cut_and_a_failure():
    import inspect
    src = inspect.getsource(audit_runner.run_audit)
    assert "__visual_guard__" in src and "__visual_failed__" in src
    # the skip reason distinguishes the two causes
    assert '"visual guard" if _over else "visual budget"' in src

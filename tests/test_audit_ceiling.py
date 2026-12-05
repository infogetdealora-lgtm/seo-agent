import inspect
from app.core.audit import runner
from app.core.visual import runner as vr


def test_visual_phase_gets_remaining_time():
    assert "max_seconds" in inspect.signature(vr.run_visual_audit).parameters
    src = inspect.getsource(runner)
    assert "audit_visual_extra_s" in src and "max_seconds=left_total" in src


def test_skip_marker_exists():
    assert issubclass(runner._VisualSkipped, Exception)

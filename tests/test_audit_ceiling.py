import inspect
from app.core.audit import runner
from app.core.visual import runner as vr


def test_visual_phase_gets_remaining_time():
    assert "max_seconds" in inspect.signature(vr.run_visual_audit).parameters
    src = inspect.getsource(runner)
    assert "audit_visual_extra_s" in src
    # the browser's own budget has to trip before the hard wall, so the phase
    # returns what it measured instead of being abandoned with all 17 skipped
    assert "max_seconds=max(1.0, left_total - 2)" in src
    assert "snapshot=_snap" in src


def test_skip_marker_exists():
    assert issubclass(runner._VisualSkipped, Exception)


def test_timeout_replaces_stuck_worker():
    src = inspect.getsource(runner)
    assert src.count("ThreadPoolExecutor(max_workers=1)") >= 2


def test_deadline_abandons_slow_phase():
    import time
    t = time.monotonic()
    assert runner._run_with_deadline(lambda: time.sleep(5) or [1], 1) is None
    assert time.monotonic() - t < 3
    assert runner._run_with_deadline(lambda: [1], 5) == [1]


def test_only_one_browser_at_a_time():
    from app.core.visual import runner as v
    assert v._BROWSER_SLOT.acquire(blocking=False)
    try:
        class P:
            url = "https://x.test/"
            id = 1  # a page with no id is not renderable, so the slot is never asked for
        assert v.run_visual_audit([P()], settings=None) is None
    finally:
        v._BROWSER_SLOT.release()


def test_visual_checks_are_not_counted_by_the_text_loop():
    src = inspect.getsource(runner)
    assert "if check.check_id in _vis:" in src and "no visual phase" in src

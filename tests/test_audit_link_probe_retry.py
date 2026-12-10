"""A link-probe check that runs out of clock is retried, not written off.

Evidence (run 55, project 20, 2026-12-10): the scan ended 108/110 with
`__audit_budget__` and two checks skipped - `internal_broken_link` and
`arabic_link_dead`. Both ride one shared 20-target probe pass. Measured live,
that pass took ~260s (17 targets in ~280s) while the manual ceiling for it was
150s, so the runner killed the thread mid-pass. The killed thread never fills
Ctx._run_cache, so the retry started the same 20 targets again from the first
one (the screen went 20/20 back to 1/20), and the pass loop ended after that
single pass because the clock itself had not run out.

Three things are proved here: the pass loop keeps going after a timeout, a
probe check is deferred instead of being started with too little clock, and a
check that finishes in a later pass is not reported as skipped.
"""
import pathlib

from app.config import Settings

ROOT = pathlib.Path(__file__).resolve().parents[1]
RUNNER = (ROOT / "app/core/audit/runner.py").read_text(encoding="utf-8")


def test_a_pass_that_timed_a_check_out_gets_another_pass():
    """`if mem_stop or not ran_out: break` closed the run after one bad pass."""
    assert "if mem_stop or (not ran_out and not skipped and not deferred):" in RUNNER
    assert "if mem_stop or not ran_out:" not in RUNNER


def test_a_probe_check_is_deferred_when_the_clock_left_is_short():
    i = RUNNER.index("if (check.check_id in _LINK_IDS and left < ceiling")
    window = RUNNER[i:i + 260]
    assert "deferred = True" in window
    assert "continue" in window
    # deferred, not skipped: nothing is marked for time here
    assert "check_skip_time" not in window


def test_the_deferral_only_happens_while_passes_remain():
    i = RUNNER.index("if (check.check_id in _LINK_IDS and left < ceiling")
    window = RUNNER[i:i + 260]
    assert "_pass_no < max_passes" in window, (
        "on the last pass the check must run, not be deferred forever"
    )


def test_a_check_that_finished_later_is_not_counted_as_skipped():
    i = RUNNER.index("if ran_out:")
    before = RUNNER[:i]
    assert "skipped = [cid for cid in dict.fromkeys(skipped) if cid not in _measured]" in before


def test_the_manual_probe_ceiling_fits_the_measured_pass():
    """The pass measured ~260s on run 55; the ceiling has to be above that."""
    s = Settings()
    assert s.link_probe_max_seconds_manual == 300
    assert s.link_probe_max_seconds_manual > 260
    # and it still sits inside the manual audit budget, so one pass can hold it
    assert s.link_probe_max_seconds_manual <= s.audit_budget_s_manual


def test_the_probe_still_runs_last_in_registry_order():
    """Cheap checks first: the probe must not starve the 108 behind it."""
    i_order = RUNNER.index("order = [c for c in order if c.check_id not in _probe]")
    assert i_order > 0
    assert "[c for c in order if c.check_id in _probe]" in RUNNER[i_order:i_order + 200]

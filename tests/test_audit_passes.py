"""Item 90: the audit must hand its memory back and finish its checks.

Evidence (2026-12-06, project 20): run 49 was refused at the door with
rss_mb=370.9 against cap 350 while the process was idle - the memory was
reachable but the heap had never been handed back. Run 48 finished 991 pages and
then hit its 450s budget with 4 checks skipped. Two different ceilings, one
result: the scan never finishes.
"""
import pathlib

from app.config import Settings

ROOT = pathlib.Path(__file__).resolve().parents[1]
RUNNER = (ROOT / "app/core/audit/runner.py").read_text(encoding="utf-8")
CRAWL = (ROOT / "app/core/crawler/crawl.py").read_text(encoding="utf-8")


def test_the_start_ceiling_is_measured_after_the_heap_is_handed_back():
    """Run 49's 370.9MB must be trimmed first, then judged."""
    src = RUNNER
    i_before = src.index("_before_mb = _mem.current_mb()")
    i_gc = src.index("_mem.gc_now()")
    i_trim = src.index("_mem.trim()", i_before)
    i_after = src.index("_start_mb = _mem.current_mb()")
    assert i_before < i_gc < i_after
    assert i_before < i_trim < i_after
    # and the number is written down, so the next report has a before and after
    assert '"audit start mem"' in src
    assert "before={_before_mb} after={_start_mb}" in src


def test_the_collection_only_runs_when_it_can_change_the_verdict():
    """A full gc plus malloc_trim on every start cost the suite 4x its time."""
    src = RUNNER
    i_if = src.index("if over_memory_cap(_before_mb, _cap_probe):")
    i_gc = src.index("_mem.gc_now()")
    assert i_if < i_gc, "the gc must sit inside the over-cap check"


def test_running_out_of_clock_hands_the_rest_to_another_pass():
    """No check is skipped for time any more: the pass ends, the next one starts."""
    src = RUNNER
    assert "for _pass_no in range(1, max_passes + 1):" in src
    assert "ran_out = True" in src
    # the budget branch must not skip a check any more
    i_left = src.index("if left <= 0:")
    i_break = src.index("ran_out = True")
    window = src[i_left:i_break]
    assert "check_skip_time" not in window, (
        "running out of clock must hand the check to the next pass, not skip it"
    )


def test_each_pass_reads_what_is_left_from_this_runs_own_set():
    """The live progress store is shared memory: a check another run touched is
    not this run's result (item 78). The pass keeps its own set instead."""
    src = RUNNER
    assert "_measured = set(_settled)" in src
    assert "order = [c for c in order if c.check_id not in _vis and c.check_id not in _measured]" in src
    assert "_ckpt = _pg.saved_from(run) or _ckpt" not in src, (
        "reading the checkpoint back after saving mixes the shared store in"
    )
    # a check that finished is not redone
    assert 'if check.check_id in _settled:' in src
    assert "_measured.add(check.check_id)" in src


def test_the_pass_cap_is_a_setting_not_a_hidden_constant():
    assert Settings().audit_max_passes == 3


def test_a_run_that_uses_every_pass_still_reads_incomplete():
    """All passes spent and the clock still out: the unmeasured checks are named."""
    src = RUNNER
    i_after_loop = src.index("if ran_out:")
    window = src[i_after_loop:i_after_loop + 900]
    assert 'skipped.append(c.check_id)' in window
    assert '_pg.check_skip_time(run.id, c.check_id, "audit budget")' in window
    assert '"audit passes spent"' in window


def test_the_crawl_lets_go_of_the_rows_it_wrote():
    """The identity map kept every Page: 1000 of them is most of the 370MB."""
    src = CRAWL
    assert "for _obj in list(db.identity_map.values()):" in src
    assert "isinstance(_obj, Page)" in src
    assert "db.expunge(_obj)" in src
    # and the heap goes back to the OS every 25 pages, not every page
    assert "if len(seen) % 25 < len(batch):" in src
    assert '_mem90.note("crawl trim"' in src


def test_the_run_row_stays_attached_to_the_session():
    """Expunging the crawl run itself would silently stop the heartbeat."""
    src = CRAWL
    assert "db.expunge_all()" not in src

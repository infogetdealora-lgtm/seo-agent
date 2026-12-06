"""Item 80: where the 512MB goes, measured in the live process.

Free Render shows no memory metrics ("upgrade to view application metrics"),
and the audit was OOM-killed twice (Dec 5 11:18 zpsjp, Dec 6 01:05 plzml, both
"used over 512MB"). The audit now leaves one debug_errors row per phase with
the process RSS, so the next live run answers it with a number.
"""
import inspect

from app.core import memlog
from app.core.audit import runner


def test_rss_is_read_from_proc():
    mb = memlog.rss_mb()
    assert mb is not None and mb > 5  # a running interpreter is never 5MB


def test_note_writes_one_row_with_the_number(monkeypatch):
    seen = []

    def fake_record(exc, *, where="", path="", method="", user="", extra=""):
        seen.append((where, path, extra))
        return 1

    monkeypatch.setattr("app.core.debuglog.record_error", fake_record)
    mb = memlog.note("audit start", "run=42 pages=1000")
    assert mb is not None
    assert len(seen) == 1
    where, path, extra = seen[0]
    assert where == "memory" and path == "audit start"
    assert f"rss_mb={mb}" in extra and "pages=1000" in extra


def test_a_broken_recorder_never_breaks_the_audit(monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("db down")

    monkeypatch.setattr("app.core.debuglog.record_error", boom)
    assert memlog.note("audit end") is not None  # returns the number, raises nothing


def test_the_audit_notes_every_phase():
    src = inspect.getsource(runner.run_audit)
    for tag in ("audit start", "audit pages loaded", "audit text done",
                "visual start", "visual done", "audit end"):
        assert f'"{tag}"' in src, tag
    # the page count is logged with the load, so the OOM row says how many pages
    assert "pages={len(all_pages)}" in src


def test_the_visual_phase_says_its_parallelism_and_has_a_guard():
    """One Chromium at a time is a fact, not a guess: the phase logs it."""
    from app.core.visual import runner as v
    src = inspect.getsource(v._render)
    assert "concurrency=1" in src
    assert "1 page at a time" in src
    assert src.index("_rss_over(guard_mb)") < src.index("page.goto")
    assert v.MEM_GUARD_MB == 300.0


def test_the_guard_reads_the_whole_container(monkeypatch):
    from app.core.visual import runner as v
    monkeypatch.setattr("app.core.memlog.in_container", lambda: True)  # the 512MB box
    monkeypatch.setattr("app.core.memlog.current_mb", lambda: 450.0)
    assert v._rss_over(300) == (True, 450.0)
    monkeypatch.setattr("app.core.memlog.current_mb", lambda: 120.0)
    assert v._rss_over(300) == (False, 120.0)
    monkeypatch.setattr("app.core.memlog.current_mb", lambda: None)
    assert v._rss_over(300) == (False, None)

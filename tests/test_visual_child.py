"""The browser phase runs in a child process (item 82).

Measured on run 46 (2026-12-06, build ea33285): the audit reaches 332.8MB of
container memory when the text checks end, the 300MB guard then stops the
browser before it launches, and the 17 visual checks are skipped on every
1000-page run. A child interpreter starts without the audit's leftovers, so the
browser gets its own room while the parent keeps its guard.

What is proved here: the parent never spawns a child when it is already over the
guard, the child's JSON is read and turned into issues, a broken child is a
skipped phase and never an exception, and the worker builds the page list it was
given instead of inventing one.
"""
import json
import subprocess
import sys

import pytest

from app.core.audit import runner as audit_runner
from app.core.visual import runner as visual_runner
from app.core.visual import worker


def _proc(stdout: str, rc: int = 0, stderr: str = ""):
    return subprocess.CompletedProcess(args=["python"], returncode=rc,
                                       stdout=stdout, stderr=stderr)


def test_a_parent_over_the_guard_never_spawns_the_child(monkeypatch):
    monkeypatch.setattr("app.core.memlog.current_mb", lambda: 400.0)
    monkeypatch.setattr("app.core.memlog.in_container", lambda: True)  # the 512MB box
    monkeypatch.setattr("app.core.debuglog.record_error", lambda *a, **k: 1)
    spawned = []
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: spawned.append(a))
    issues, measured = visual_runner.run_visual_isolated(
        [], settings=None, max_pages=1, max_seconds=30)
    assert (issues, measured) == ([], False)
    assert spawned == []


def test_the_child_issues_are_read_back(monkeypatch):
    monkeypatch.setattr("app.core.memlog.current_mb", lambda: 200.0)
    monkeypatch.setattr("app.core.memlog.in_container", lambda: True)  # the 512MB box
    monkeypatch.setattr("app.core.debuglog.record_error", lambda *a, **k: 1)
    found = [{"check_id": "visual_overflow", "url": "https://t.test/",
              "evidence": {"viewport": "390x844"}}]
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: _proc(
        json.dumps({"ok": True, "measured": True, "issues": found}) + "\n"))
    issues, measured = visual_runner.run_visual_isolated(
        [], settings=None, max_pages=1, max_seconds=30)
    assert measured is True
    assert issues == found


def test_a_broken_child_is_a_skipped_phase_not_an_exception(monkeypatch):
    monkeypatch.setattr("app.core.memlog.current_mb", lambda: 200.0)
    monkeypatch.setattr("app.core.memlog.in_container", lambda: True)  # the 512MB box
    monkeypatch.setattr("app.core.debuglog.record_error", lambda *a, **k: 1)
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: _proc(
        json.dumps({"ok": False, "error": "RuntimeError: boom"}), rc=1,
        stderr="Traceback..."))
    assert visual_runner.run_visual_isolated([], settings=None) == ([], False)


def test_a_child_that_prints_nothing_is_not_measured(monkeypatch):
    monkeypatch.setattr("app.core.memlog.current_mb", lambda: 200.0)
    monkeypatch.setattr("app.core.memlog.in_container", lambda: True)  # the 512MB box
    monkeypatch.setattr("app.core.debuglog.record_error", lambda *a, **k: 1)
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: _proc(""))
    assert visual_runner.run_visual_isolated([], settings=None) == ([], False)


def test_the_worker_renders_the_pages_it_was_given(monkeypatch):
    seen = {}

    def fake(pages, settings=None, max_pages=1, max_seconds=None, snapshot=None):
        seen["pages"] = [(p.id, p.url) for p in pages]
        seen["max_pages"] = max_pages
        seen["viewports"] = settings.visual_viewports
        return [{"check_id": "visual_overflow"}]

    monkeypatch.setattr(visual_runner, "run_visual_audit", fake)
    payload = {"pages": [{"id": 7, "url": "https://t.test/"},
                         {"id": 8, "url": ""}],
               "viewports": "1440x900", "max_pages": 1, "max_seconds": 20}
    monkeypatch.setattr(sys, "stdin", type("S", (), {
        "read": staticmethod(lambda: json.dumps(payload))})())
    out = []
    monkeypatch.setattr("builtins.print", lambda s="", **k: out.append(s))
    assert worker.main() == 0
    assert seen["pages"] == [(7, "https://t.test/")]  # the empty url is dropped
    assert seen["max_pages"] == 1 and seen["viewports"] == "1440x900"
    data = json.loads(out[-1])
    assert data["ok"] and data["measured"] is True
    assert data["issues"] == [{"check_id": "visual_overflow"}]


def test_a_worker_with_no_pages_measures_nothing(monkeypatch):
    monkeypatch.setattr(sys, "stdin", type("S", (), {
        "read": staticmethod(lambda: json.dumps({"pages": []}))})())
    out = []
    monkeypatch.setattr("builtins.print", lambda s="", **k: out.append(s))
    assert worker.main() == 0
    assert json.loads(out[-1])["measured"] is False


def test_the_audit_uses_the_child_by_default():
    import inspect
    src = inspect.getsource(audit_runner.run_audit)
    assert "run_visual_isolated(" in src
    assert 'getattr(settings, "visual_subprocess", True)' in src
    # and the in-process path is still there for the fallback
    assert "_visual_findings(" in src


def test_the_flag_exists_and_defaults_to_on():
    from app.config import get_settings
    assert get_settings().visual_subprocess is True

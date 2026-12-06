"""Item 89: the audit must stop at its memory ceiling, keep what it measured
and say why.

Evidence (2026-12-06): the 15:40 scan stopped at "incomplete — 993 pages" of
1000, the log said `audit refused` with rss_mb=370.9, and 0 of 110 checks had
run. The process was killed, so nothing explained it and the partial work was
unreadable.
"""
import json
import pathlib
import re

from app.config import Settings
from app.core.audit.runner import memory_stop_line, over_memory_cap

ROOT = pathlib.Path(__file__).resolve().parents[1]


def test_over_memory_cap_reads_the_number():
    assert over_memory_cap(370.9, 350) is True
    assert over_memory_cap(349.9, 350) is False
    assert over_memory_cap(350, 350) is True


def test_over_memory_cap_is_off_when_the_machine_has_room():
    # memlog.guard_cap returns None where the limit is big or unknown
    assert over_memory_cap(370.9, None) is False
    assert over_memory_cap(None, 350) is False


def test_the_stop_line_carries_both_numbers_and_the_position():
    line = memory_stop_line(45, 12, 110, 370.9, 350)
    assert "370.9MB" in line and "350MB" in line
    assert "check 12/110" in line
    assert "run=45" in line


def test_the_cap_is_a_setting_not_a_hidden_constant():
    assert Settings().audit_max_rss_mb == 350


def test_the_check_loop_stops_on_memory_and_marks_the_run():
    src = (ROOT / "app/core/audit/runner.py").read_text(encoding="utf-8")
    # the heap is handed back and measured between checks
    assert "_mem.trim()" in src
    assert "over_memory_cap(_mem_mb, _mem_cap)" in src
    # the stop is recorded with the reason, not swallowed
    assert '"audit stopped"' in src
    assert "memory_stop_line(" in src
    # the run says memory, not budget, when memory is what stopped it
    assert 'run.error = "__audit_memory__" if mem_stop else "__audit_budget__"' in src
    # the checks that never ran are shown as skipped, never left pending
    assert '_pg.check_skip(run.id, cid, "audit memory")' in src


def test_the_finished_run_keeps_the_memory_marker():
    src = (ROOT / "app/core/crawler/job.py").read_text(encoding="utf-8")
    assert '"__audit_memory__"' in src, (
        "a run cut by memory must stay Incomplete after the audit returns"
    )


def test_the_screen_explains_the_memory_stop():
    tpl = (ROOT / "app/web/templates/project.html").read_text(encoding="utf-8")
    assert "__audit_memory__" in tpl
    assert "project.incomplete.memory" in tpl
    for lang in ("ar", "en"):
        data = json.loads((ROOT / f"app/locales/{lang}.json").read_text(encoding="utf-8"))
        for key in ("project.incomplete.memory", "project.audit_progress_memory",
                    "scan.why.memory"):
            assert key in data, f"{lang} is missing {key}"
            assert data[key].strip(), f"{lang}:{key} is empty"


def test_the_memory_note_names_the_check_that_stopped_it():
    src = (ROOT / "app/core/audit/runner.py").read_text(encoding="utf-8")
    m = re.search(r'_mem\.note\("audit stopped",(.*?)\)\n', src, re.S)
    assert m, "the stop must be logged with _mem.note"
    block = m.group(1)
    assert "rss=" in block and "cap=" in block and "check=" in block

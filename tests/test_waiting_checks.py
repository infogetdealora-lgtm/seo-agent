"""Item 76: a check queued behind a later phase is neither done nor skipped.

The 17 browser checks sat at pending through the whole text audit, so the live
counter read 45 done / 6 skipped while the final answer was 45 / 23 and the
person watching could not tell that 17 checks were still coming (Fathi,
2026-12-05).
"""
import inspect

from app.core import progress as pg
from app.core.audit import runner
from app.core.visual.checks import VISUAL_IDS


def test_a_waiting_check_is_counted_as_waiting_only():
    pg.clear_run(7)
    pg.init_run(7, [("title_missing", "عنوان ناقص", "Missing title"),
                    (VISUAL_IDS[0], "تمرير أفقي", "Scrolls sideways")])
    pg.check_waiting(7, VISUAL_IDS[0], "بعد التحليل النصي")
    snap = pg.snapshot(7)
    assert snap["checks_waiting"] == 1
    assert snap["checks_done"] == 0 and snap["checks_skipped"] == 0
    assert [c["state"] for c in snap["checks"] if c["id"] == VISUAL_IDS[0]] == [pg.WAITING]
    pg.clear_run(7)


def test_the_audit_queues_the_browser_checks_before_the_text_loop():
    src = inspect.getsource(runner.run_audit)
    assert "check_waiting" in src
    assert src.index("check_waiting") < src.index("for check in order:")


def test_the_live_payload_carries_the_waiting_count():
    from app.web import routes
    snap = {"stage": "audit", "page_done": 1, "page_total": 1,
            "checks": [{"id": "x", "ar": "س", "en": "x", "state": "waiting", "n": 0}],
            "checks_done": 0, "checks_failed": 0, "checks_skipped": 0,
            "checks_waiting": 1, "checks_total": 1}
    out = routes._live_payload(snap, "ar")
    assert out["checks_waiting"] == 1

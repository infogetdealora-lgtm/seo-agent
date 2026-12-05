"""A check the audit had no time for is skipped, not done and not failed.

Calling it failed made /status read «68/68 done» on a scan where 31 checks
never ran, and the run looked complete while the card said Incomplete
(Ahmed, 2026-12-05)."""
import os

os.environ.setdefault("DATABASE_URL", "sqlite:////tmp/audit_skipped.db")
os.environ.setdefault("SECRET_KEY", "test-secret-key")

from app.core import progress as pg  # noqa: E402


_NEXT = [990000]


def _run():
    _NEXT[0] += 1
    run_id = _NEXT[0]
    pg.init_run(run_id, [("a", "أ", "a"), ("b", "ب", "b"), ("c", "ج", "c")])
    return run_id


def test_a_skipped_check_is_counted_apart():
    run_id = _run()
    pg.check_done(run_id, "a", 3)
    pg.check_skip(run_id, "b", "audit budget")
    pg.check_skip(run_id, "c", "audit budget")
    snap = pg.snapshot(run_id)
    assert snap["checks_done"] == 1
    assert snap["checks_skipped"] == 2
    assert snap["checks_failed"] == 0
    assert snap["checks_total"] == 3


def test_a_skipped_check_is_not_shown_as_done():
    run_id = _run()
    pg.check_skip(run_id, "a", "audit budget")
    states = {c["id"]: c["state"] for c in pg.snapshot(run_id)["checks"]}
    assert states["a"] == "skipped"
    assert states["b"] == "pending"


def test_the_live_payload_carries_the_skipped_count():
    from app.web.routes import _live_payload
    run_id = _run()
    pg.check_skip(run_id, "a", "audit budget")
    out = _live_payload(pg.snapshot(run_id), "en")
    assert out["checks_skipped"] == 1

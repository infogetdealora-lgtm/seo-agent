"""Item 88: on a 1000-page run the browser must actually run.

Run 46 measured the container at 346.8MB when the text checks ended, and the
guard - written for a browser sharing this process's heap - refused before the
child was even spawned, so all 17 visual checks were skipped on every big crawl.
The child has a heap of its own: the number to compare is the room left in the
container, and the ceiling the child must respect is the container limit minus a
safety margin, not the in-process 300MB guard.
"""
import app.core.memlog as M
from app.core.visual import runner as R


def _small_box(monkeypatch, limit=512.0):
    monkeypatch.setattr(M, "guard_cap", lambda default: float(default))
    monkeypatch.setattr(M, "limit_mb", lambda: limit)


def test_a_parent_at_346mb_no_longer_blocks_the_browser(monkeypatch):
    """The exact number from run 46."""
    _small_box(monkeypatch)
    room = R.visual_room(346.8)
    assert room["spawn"] is True
    assert room["room_mb"] == 125.2
    # not enough for three viewports, enough for one
    assert room["viewports"] == "one"


def test_a_thin_parent_gets_the_full_three_viewports(monkeypatch):
    _small_box(monkeypatch)
    room = R.visual_room(200.0)
    assert room["spawn"] is True and room["viewports"] == "full"


def test_a_container_with_no_room_still_refuses_and_says_the_numbers(monkeypatch):
    _small_box(monkeypatch)
    room = R.visual_room(480.0)
    assert room["spawn"] is False
    assert room["room_mb"] == -8.0
    assert room["limit_mb"] == 512.0


def test_the_child_ceiling_is_the_container_not_the_in_process_guard(monkeypatch):
    _small_box(monkeypatch)
    room = R.visual_room(346.8)
    assert room["guard_mb"] == 472.0, "512 - 40 safety"
    assert room["guard_mb"] > R.MEM_GUARD_MB, "300 would cut the child at once"


def test_a_big_machine_keeps_the_old_behaviour(monkeypatch):
    monkeypatch.setattr(M, "guard_cap", lambda default: None)
    room = R.visual_room(900.0)
    assert room["spawn"] is True and room["guard_mb"] == R.MEM_GUARD_MB


def test_the_child_payload_carries_the_ceiling_and_the_narrow_viewport(monkeypatch):
    _small_box(monkeypatch)
    seen = {}

    class _Proc:
        returncode = 0
        stdout = '{"ok": true, "measured": true, "issues": []}'
        stderr = ""

    def fake_run(cmd, **kw):
        import json
        seen.update(json.loads(kw.get("input") or "{}"))
        return _Proc()

    monkeypatch.setattr(M, "current_mb", lambda: 346.8)
    monkeypatch.setattr(M, "trim", lambda: 346.8)
    monkeypatch.setattr("subprocess.run", fake_run)
    pages = [type("P", (), {"id": i, "url": "https://t.test/%s" % i}) for i in range(3)]
    R.run_visual_isolated(pages, settings=None, max_pages=1, max_seconds=30)
    assert seen["guard_mb"] == 472.0
    assert seen["viewports"] == "390x844"


def test_trim_reports_a_number_and_never_raises():
    got = M.trim()
    assert got is None or isinstance(got, float)


def test_trim_is_safe_and_the_room_arithmetic_is_what_protects_us():
    """Measured here, not assumed: freeing 400k objects returned the RSS under
    gc alone on this build (185.3MB peak -> 11.6MB), and trim added nothing
    (11.8MB). So trim is a cheap attempt, not the fix - the fix is that the
    child is judged on the room left in the container instead of on the
    in-process 300MB guard. This test pins the measurement so nobody later
    believes trim is doing the work."""
    import gc
    before = M.rss_mb()
    if before is None:
        return
    data = [{"k": i, "v": str(i) * 4, "x": [i] * 3} for i in range(400000)]
    peak = M.rss_mb()
    del data
    gc.collect()
    after_gc = M.rss_mb()
    after_trim = M.trim()
    if after_trim is None:
        return
    assert peak is not None and peak - before >= 100, (before, peak)
    assert after_gc is not None and after_gc - before < 40, (before, after_gc)
    assert after_trim <= after_gc + 5, "trim must never cost memory"

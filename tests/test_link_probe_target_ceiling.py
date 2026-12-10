"""One probe target must never own the pass.

Run 55 (project 20, 2026-12-10, build 8ca64d1): the link pass reached 5 of 20
targets and then sat on one target for four minutes. Every hop of a redirect
pays the 6s spacing, a 15s request timeout and up to 60s of Retry-After, and
MAX_HOPS multiplies all three - one hostile target is enough to burn the whole
ceiling. The runner killed the check, the abandoned thread never filled the
shared cache, the second link check probed the same targets again, and the run
closed 110/112 with one check stuck in 'running'.

Proved here: a target past its own ceiling is cut and marked unverified, the
pass stops a little under the runner's ceiling so it can hand back what it
measured, and a timed-out link check names its siblings instead of leaving one
of them running forever.
"""
import pathlib

from app.config import Settings

ROOT = pathlib.Path(__file__).resolve().parents[1]
RUNNER = (ROOT / "app/core/audit/runner.py").read_text(encoding="utf-8")
ARABIC = (ROOT / "app/core/audit/checks/arabic_links.py").read_text(encoding="utf-8")


def test_a_target_past_its_ceiling_is_cut_and_marked_unverified(monkeypatch):
    import app.core.audit.linkprobe as lp

    clock = {"t": 0.0}

    def mono():
        clock["t"] += 1.0
        return clock["t"]

    monkeypatch.setattr(lp.time, "monotonic", mono)
    monkeypatch.setattr(lp.time, "sleep", lambda _s: None)
    calls = []

    class R:
        status_code = 302
        headers = {"location": "/hop"}
        text = ""

    class C:
        def __init__(self, *a, **k):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def get(self, url, follow_redirects=False):
            calls.append(url)
            return R()

    monkeypatch.setattr(lp.httpx, "Client", C)
    out = lp.probe_targets({"https://x.example/a"}, interval=5,
                           per_target_s=5, max_seconds=600)
    entry = out["https://x.example/a"]
    assert entry["unverified"] is True
    assert len(calls) <= lp.MAX_HOPS - 1, (
        "the target ran to the hop limit instead of being cut by its ceiling"
    )


def test_the_pass_stops_under_the_runner_ceiling():
    """A pass killed by the runner returns nothing; one that stops itself
    returns what it measured."""
    assert 'max_secs = max(30.0, float(max_secs) * 0.8)' in ARABIC
    assert "per_target_s=per_target_s" in ARABIC


def test_the_per_target_ceiling_is_a_setting():
    s = Settings()
    assert s.link_probe_per_target_s == 30
    assert s.link_probe_per_target_s < s.link_probe_max_seconds_manual


def test_a_timed_out_link_check_names_its_siblings():
    i = RUNNER.index('if check.check_id in _LINK_IDS:')
    window = RUNNER[i:i + 700]
    assert "for _cid in _LINK_IDS - {check.check_id}:" in window
    assert "_pg.check_skip_time(run.id, _cid" in window


def test_a_stuck_request_is_abandoned_by_the_hard_ceiling(monkeypatch):
    """httpx's timeout is per socket operation: a server that trickles keeps
    resetting it, so the ceiling has to be a wall around the whole target."""
    import time as _t
    import app.core.audit.linkprobe as lp

    class C:
        def __init__(self, *a, **k):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def get(self, url, follow_redirects=False):
            _t.sleep(3)          # longer than the ceiling
            raise AssertionError("the pass waited for a stuck request")

    monkeypatch.setattr(lp.httpx, "Client", C)
    t0 = _t.monotonic()
    out = lp.probe_targets({"https://x.example/a"}, interval=5,
                           per_target_s=1, max_seconds=60)
    took = _t.monotonic() - t0
    assert out["https://x.example/a"]["unverified"] is True
    assert took < 2.5, f"the pass waited {took:.1f}s for one stuck target"

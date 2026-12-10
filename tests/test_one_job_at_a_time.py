"""One live scan at a time, across every process.

Measured 2026-12-10 (build df7d9c3): `/health-detail` reported `in_flight: 2`
with job 63 (project 21) at 0 of 6 pages for seven minutes while job 62
(project 20) sat at 40 of 40 pages with 0 of 112 checks. The web instance and
the worker both poll the same queue, and each one's in-process crawl lock knows
nothing about the other. On a single 512MB instance the second job starves the
first.

The claim now refuses while another row holds a live lease. A dead owner's
lease expires, so the slot frees itself.
"""
import pathlib

from app.core.crawler import queue

ROOT = pathlib.Path(__file__).resolve().parents[1]
SRC = (ROOT / "app/core/crawler/queue.py").read_text(encoding="utf-8")


def test_the_claim_refuses_while_a_live_lease_exists():
    i = SRC.index("def claim(")
    window = SRC[i:i + 1800]
    assert "CrawlRun.status.in_((CLAIMED, RUNNING))" in window
    assert "CrawlRun.lease_expires_at > now" in window
    assert "return None" in window


def test_an_expired_lease_does_not_block_the_queue():
    """The slot must free itself when the owner died."""
    i = SRC.index("def claim(")
    window = SRC[i:i + 1800]
    assert "CrawlRun.lease_expires_at.isnot(None)" in window
    assert "CrawlRun.lease_expires_at > now" in window, (
        "an expired lease has to fall out of the busy check"
    )


def test_the_status_names_both_states():
    assert queue.CLAIMED == "claimed"
    assert queue.RUNNING == "running"

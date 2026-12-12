"""A capped crawl must not call a page "missing" that it never fetched.

Measured 2026-12-10 on project 20 (couponatkom): the scan ran 40 pages of a
40-page cap, /about-us/ answers 200 on the live site, the about-path regex
matches it - and the scan still reported «لا توجد صفحة من نحن» as a high
issue, because the check only looks at the pages this run crawled. That is
"cannot tell", not "missing", and it dragged the health score down with a
finding that is not true.
"""
import pathlib

from app.core.audit.base import Ctx

ROOT = pathlib.Path(__file__).resolve().parents[1]
TRUST = (ROOT / "app/core/audit/checks/trust.py").read_text(encoding="utf-8")
RUNNER = (ROOT / "app/core/audit/runner.py").read_text(encoding="utf-8")


def test_a_capped_crawl_is_marked_partial():
    assert "partial_crawl: bool = False" in (ROOT / "app/core/audit/base.py").read_text(encoding="utf-8")
    # a cap reached OR links still waiting on the frontier both mean "partial"
    assert "_partial = bool((_cap and len(all_pages) >= _cap) or _left)" in RUNNER
    assert "partial_crawl=_partial" in RUNNER
    assert 'getattr(settings, "max_crawl_pages", 0)' in RUNNER


def test_a_partial_crawl_downgrades_the_site_wide_verdict():
    assert 'or bool(getattr(ctx, "partial_crawl", False))' in TRUST
    i = TRUST.index('or bool(getattr(ctx, "partial_crawl", False))')
    # the flag feeds the same branch the small-crawl case uses
    assert "small = (" in TRUST[max(0, i - 400):i]


def test_ctx_defaults_to_a_complete_crawl():
    c = Ctx(pages=[], all_pages=[], base_url="https://x.example", settings=None)
    assert c.partial_crawl is False

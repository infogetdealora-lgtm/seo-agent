"""Rules from the parent (2026-12-08) on how an issue row is presented:

1. A row that says "slow" must print the measured number AND its limit.
2. A link the probe could not judge is not a problem: it never becomes a row.
"""
import pathlib
import re

ROOT = pathlib.Path(__file__).resolve().parents[1]


def test_slow_ttfb_declares_its_thresholds():
    src = (ROOT / "app/core/audit/checks/speed.py").read_text(encoding="utf-8")
    assert "TTFB_GOOD_MS = 800" in src
    assert "TTFB_SLOW_MS = 2000" in src
    # the row carries the measurement and the limit it was judged against
    assert '"ms": ms' in src and '"limit_ms": limit' in src


def test_slow_ttfb_is_registered():
    from app.core.audit import checks  # noqa: F401  (registers every check)
    from app.core.audit.base import REGISTRY
    assert "slow_ttfb" in REGISTRY


def test_arabic_links_never_emits_unverified_rows():
    src = (ROOT / "app/core/audit/checks/arabic_links.py").read_text(encoding="utf-8")
    emits = re.findall(r'emit\(\s*"link_unverified"', src)
    assert not emits, "link_unverified must not produce an issue row"


def test_issue_detail_renders_facts():
    tpl = (ROOT / "app/web/templates/issues_zx.html").read_text(encoding="utf-8")
    assert "detail.facts" in tpl and "iss-facts" in tpl
    routes = (ROOT / "app/web/routes_gsc.py").read_text(encoding="utf-8")
    assert "_issue_facts(" in routes

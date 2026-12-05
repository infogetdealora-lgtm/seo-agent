"""Item 66: the dashboard and the overview must show the live scan, not the
numbers the row carried when the page was rendered (288 pages and "Last scan
11:05" stayed on screen while the crawl was at page 800)."""
import pathlib

from app import i18n

ROOT = pathlib.Path(__file__).resolve().parents[1]


def test_the_strip_polls_the_status_endpoint():
    js = (ROOT / "app/web/static/scan-live.js").read_text()
    assert "/status" in js
    assert "setTimeout(tick, 1500)" in js


def test_dashboard_and_overview_carry_the_strip():
    for name in ("dashboard.html", "overview.html"):
        html = (ROOT / "app/web/templates" / name).read_text()
        assert 'id="scan-live"' in html, name
        assert "scan-live.js" in html, name
        assert 'id="scan-pages"' in html, name


def test_both_languages_have_the_strip_keys():
    for k in ("live.open", "live.sum", "live.wait", "live.phase.crawl",
              "live.phase.audit"):
        assert i18n.t(k, "ar") != k, k
        assert i18n.t(k, "en") != k, k


def test_a_changed_run_reloads_a_stale_page():
    js = (ROOT / "app/web/static/scan-live.js").read_text()
    assert "data-run-id" in js
    assert "d.run_id" in js
    html = (ROOT / "app/web/templates/project.html").read_text()
    assert 'data-run-id="{{ run.id if run else' in html

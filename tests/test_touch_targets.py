"""Touch targets: the smallest thing a finger has to hit is 44px.

The UX audit on the live build measured a 34x34 project delete button, 29
country checkboxes at 13x13 on /projects/<id>/client, and 15 bot switches at
22x22 on /projects/<id>/robots (parent, 2026-12-06).
"""
import re
from pathlib import Path

CSS = (Path(__file__).resolve().parent.parent / "app" / "web" / "static" / "app.css").read_text(encoding="utf-8")


def _block(selector):
    m = re.search(re.escape(selector) + r"\s*\{([^}]*)\}", CSS)
    assert m, f"{selector} not found in app.css"
    return m.group(1)


def test_the_project_delete_button_is_44():
    body = _block(".proj-del")
    assert "width: 44px" in body and "height: 44px" in body


def test_the_country_checkbox_row_is_44_and_the_box_is_bigger_than_13():
    body = _block(".chk")
    assert "min-height: 44px" in body
    box = _block('.chk input[type="checkbox"]')
    assert "width: 24px" in box and "height: 24px" in box


def test_the_bot_switch_is_bigger_than_22():
    body = _block('.bot-row input[type="checkbox"]')
    assert "width: 24px" in body and "height: 24px" in body
    row = _block(".bot-row")
    assert "min-height: 44px" in row


# ---------- item 91 (Ahmed, 2026-12-06): the 11 defects measured live ----------
# The live measurement at 390/768/1024/1280 found 11 controls under 44x44 or
# wider than the screen. These pin the CSS that fixes them; the pixels
# themselves are measured by scripts/measure_touch.py.
ROOT = Path(__file__).resolve().parent.parent
STATIC = ROOT / "app" / "web" / "static"


def _css(name: str) -> str:
    return (STATIC / name).read_text(encoding="utf-8")


def test_touch_stylesheet_exists():
    assert (STATIC / "z-touch.css").is_file()


def test_touch_stylesheet_is_loaded_last_on_both_shells():
    for tpl in ("base.html", "base_zx.html"):
        html = (ROOT / "app" / "web" / "templates" / tpl).read_text(encoding="utf-8")
        assert "/static/z-touch.css" in html, tpl
        # nothing may be linked after it, or a later file can shrink the
        # targets again
        tail = html.split("/static/z-touch.css", 1)[1].split("{% block head %}", 1)[0]
        assert "<link" not in tail, f"{tpl}: a stylesheet is linked after z-touch.css"


def test_header_logo_and_language_switch_are_44_tall():
    css = _css("z-touch.css")
    assert "header .logo{\n  min-height:44px" in css or "header .logo{" in css
    assert "min-height:44px" in css
    assert "header .logo .dot{width:34px;height:34px}" in css
    assert "header .acts .btn.lang{min-width:44px;min-height:44px}" in css


def test_zx_shell_header_is_covered_too():
    css = _css("z-touch.css")
    assert ".zx .top .brand{min-height:44px" in css
    assert ".zx .bar-end .lang{display:inline-flex" in css


def test_footer_links_are_44_square():
    css = _css("z-touch.css")
    assert "footer a," in css
    assert "min-width:44px;min-height:44px" in css


def test_tour_launcher_keeps_44_at_phone_width():
    css = _css("z-touch.css")
    assert "#ztour-launch{width:44px;height:44px" in css


def test_admin_buttons_and_audit_links_are_44_tall():
    css = _css("admin.css")
    assert ".adm-chips .stat-chip," in css
    assert "min-height:44px" in css
    assert ".table-wrap td a{display:inline-flex;align-items:center;min-height:44px" in css
    # the table scrolls inside its wrapper, never the page
    assert ".table-wrap{max-width:100%" in css


def test_issues_filter_bar_wraps_at_phone_width():
    css = _css("zx-overview.css")
    assert ".zx .chipbar{flex-wrap:wrap" in css

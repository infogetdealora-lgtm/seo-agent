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

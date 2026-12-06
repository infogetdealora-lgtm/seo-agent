"""The comparison table has to be cards on a phone, in a stylesheet /landing loads.

Measured on live 113812b at 390: the table was still display:table at 600px
inside a horizontal scroller, because the card rules sat in app-v2.css, which
landing.html never links (parent, 2026-12-06).
"""
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
STATIC = ROOT / "app" / "web" / "static"


def test_landing_loads_the_stylesheet_that_carries_the_card_rules():
    landing = (ROOT / "app" / "web" / "templates" / "landing.html").read_text(encoding="utf-8")
    assert "/static/landing-sections.css" in landing
    assert "/static/app-v2.css" not in landing


def test_the_card_rules_live_in_the_loaded_stylesheet():
    css = (STATIC / "landing-sections.css").read_text(encoding="utf-8")
    assert "#compare .cmp{display:block" in css
    assert "#compare .cmp{min-width:600px}" not in css
    assert 'content:attr(data-label)' in css


def test_the_dead_copy_is_gone_from_the_unloaded_sheet():
    css = (STATIC / "app-v2.css").read_text(encoding="utf-8")
    assert "#compare .cmp-scroll{overflow:visible}" not in css

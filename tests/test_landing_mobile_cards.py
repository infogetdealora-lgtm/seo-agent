"""Phone cards: one per row so titles stay readable."""
import pathlib

CSS = (pathlib.Path(__file__).resolve().parents[1] / "app/web/static/landing-sections.css").read_text()


def test_phone_breakpoint_stacks_cards():
    assert "@media (max-width:430px){" in CSS
    block = CSS.split("@media (max-width:430px){", 1)[1]
    assert "grid-template-columns:1fr" in block
    assert "text-wrap:balance" in block

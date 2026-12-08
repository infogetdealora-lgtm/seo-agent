"""The keywords table on a phone (defect 90).

The card layout at <=820px put the cells in three equal tracks, but a track of
`1fr` cannot shrink below its content, and the volume cell carries a nowrap
source line. The table therefore ran 68px wider than the screen at 390px. The
fix is in the stylesheet, so the test pins the stylesheet: tracks that can
shrink, cells that can wrap, and no nowrap numbers inside a card.
"""
import re
from pathlib import Path

CSS = Path(__file__).resolve().parents[1] / "app/web/static/zx-overview.css"


def _mobile_block() -> str:
    """The rules that turn a keywords table into cards, nothing before them."""
    css = CSS.read_text(encoding="utf-8")
    anchor = css.index(".kw-table tr{display:grid")
    return css[anchor:anchor + 1500]


def test_the_card_tracks_can_shrink():
    block = _mobile_block()
    row = re.search(r"\.kw-table tr\{[^}]*\}", block)
    assert row, "the card row rule is gone"
    assert "repeat(3,minmax(0,1fr))" in row.group(0), row.group(0)


def test_the_cells_wrap_instead_of_pushing_the_track_open():
    block = _mobile_block()
    td = re.search(r"\.kw-table td\{[^}]*\}", block)
    assert td and "min-inline-size:0" in td.group(0), td.group(0) if td else "no td rule"
    assert re.search(r"\.kw-table \.num\{white-space:normal\}", block), "the nowrap numbers do not wrap on a card"

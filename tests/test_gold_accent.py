"""Gold accent: the identity is violet, the accent is gold (8 Dec decision)."""
import pathlib

ROOT = pathlib.Path(__file__).resolve().parents[1]
TOKENS = (ROOT / "app/web/static/tokens.css").read_text()
GOLD = (ROOT / "app/web/static/gold-accent.css").read_text()


def test_the_gold_scale_exists_with_a_real_range():
    for name in ("--gold-100", "--gold-300", "--gold-500", "--gold-600", "--gold-700"):
        assert name in TOKENS, name
    assert "--accent-gold" in TOKENS


def test_gold_is_used_on_icons_rules_and_secondary_buttons():
    assert "Gold accent layer" in GOLD
    assert ".ic-tile{background:linear-gradient(135deg,var(--gold-300),var(--gold-500))}" in GOLD
    assert ".zi.zi-feat" in GOLD and "var(--gold-600)" in GOLD
    assert "hr{border:0;height:1px;background:linear-gradient(90deg,transparent,var(--gold-500)" in GOLD
    assert ".z-btn--ghost{border-color:var(--gold-500)" in GOLD


def test_the_gold_sheet_is_the_last_one_loaded():
    """A later sheet silently overrode the accent once; order is part of the fix."""
    for name in ("landing.html", "base.html"):
        html = (ROOT / "app/web/templates" / name).read_text()
        assert html.rstrip().count("gold-accent.css") == 1, name
        last_link = [l for l in html.splitlines() if "stylesheet" in l][-1]
        assert "gold-accent.css" in last_link, name


def test_landing_card_icons_are_gold():
    assert ".card .ic,.card .ic:has(.zi){background:linear-gradient(135deg,var(--gold-300),var(--gold-500))}" in GOLD

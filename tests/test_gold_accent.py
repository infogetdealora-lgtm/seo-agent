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
    assert "hr{border:0;height:1px;background:linear-gradient(90deg,transparent,var(--gold-700)" in GOLD
    assert ".z-btn--ghost{border-color:var(--gold-700)" in GOLD
    # filled hover rules must declare their own text colour (test_ds_buttons)
    assert "hover{background:var(--gold-100);color:var(--gold-700)}" in GOLD


def test_the_gold_sheet_loads_after_the_layout_sheets():
    """A later layout sheet silently overrode the accent once, so the gold sheet
    has to come after them; z-touch.css stays last for tap-target overrides."""
    for name in ("landing.html", "base.html", "academy.html"):
        html = (ROOT / "app/web/templates" / name).read_text()
        assert html.rstrip().count("gold-accent.css") == 1, name
        links = [l for l in html.splitlines() if "stylesheet" in l]
        names = [l.split("/static/")[1].split("?")[0] for l in links]
        assert names.index("gold-accent.css") > names.index("z-icons.css"), name
        assert names[-1] == "z-touch.css", name


def test_landing_card_icons_are_gold():
    assert ".card .ic,.card .ic:has(.zi){background:linear-gradient(135deg,var(--gold-300),var(--gold-500))}" in GOLD

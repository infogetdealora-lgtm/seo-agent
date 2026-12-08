"""Gold accent: the identity is violet, the accent is gold (8 Dec decision)."""
import pathlib

ROOT = pathlib.Path(__file__).resolve().parents[1]
TOKENS = (ROOT / "app/web/static/tokens.css").read_text()
POLISH = (ROOT / "app/web/static/z-polish.css").read_text()


def test_the_gold_scale_exists_with_a_real_range():
    for name in ("--gold-100", "--gold-300", "--gold-500", "--gold-600", "--gold-700"):
        assert name in TOKENS, name
    assert "--accent-gold" in TOKENS


def test_gold_is_used_on_icons_rules_and_secondary_buttons():
    assert "GOLD ACCENT LAYER" in POLISH
    assert ".ic-tile{background:linear-gradient(135deg,var(--gold-300),var(--gold-500))}" in POLISH
    assert ".zi.zi-feat" in POLISH and "var(--gold-600)" in POLISH
    assert "hr{border:0;height:1px;background:linear-gradient(90deg,transparent,var(--gold-500)" in POLISH
    assert ".z-btn--ghost{border-color:var(--gold-500)" in POLISH

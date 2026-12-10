"""The product identity: green base with the gold accent (8 Dec 2026).

The violet family was retired to green in the same move that kept the gold
accent. Both palettes stay in tokens.css so the identity is one commit to
revert; what a unit test can hold is that every component reads the --brand-*
alias and that no component still names the retired violet family.
"""
import glob
import re

TOKENS = open("app/web/static/tokens.css", encoding="utf-8").read()
GOLD = open("app/web/static/gold-accent.css", encoding="utf-8").read()


def test_the_brand_aliases_point_at_the_green_family():
    assert "--p-green-700: #14503C;" in TOKENS
    for step in (900, 800, 700, 600, 500, 400, 300, 200, 100, 50):
        assert re.search(rf"--brand-{step}:\s+var\(--p-green-{step}\);", TOKENS)


def test_no_component_names_the_violet_family_any_more():
    offenders = []
    for f in (glob.glob("app/web/static/*.css")
              + glob.glob("app/web/templates/*.html")
              + glob.glob("app/web/templates/partials/*.html")):
        if f.endswith("tokens.css"):
            continue
        if re.search(r"var\(--p-violet-\d+\)", open(f, encoding="utf-8").read()):
            offenders.append(f)
    assert offenders == []


def test_the_gold_accent_sits_on_top_of_the_brand():
    assert "--gold-500:#C9A227;" in TOKENS
    assert "--accent-gold:var(--gold-500);" in TOKENS
    assert "var(--gold-700)" in GOLD          # gold carries text and borders


def test_the_violet_palette_is_kept_for_a_one_commit_revert():
    assert "--p-violet-700: #5B21B6;" in TOKENS

"""The product identity: green base, gold accent (Ahmed, 8 Dec 2026).

Two things a build must hold so no one can quietly switch the identity again:
every --brand-* alias reads the green scale, and no component wires the violet
scale into the brand or hard-codes one of the two identity greens.
"""
import glob
import re

TOKENS = open("app/web/static/tokens.css", encoding="utf-8").read()


def test_the_brand_aliases_read_the_green_scale():
    for step in (900, 800, 700, 600, 500, 400, 300, 200, 100, 50):
        assert re.search(rf"--brand-{step}:\s+var\(--p-green-{step}\);", TOKENS), step


def test_the_green_scale_is_the_approved_one():
    assert "--p-green-700: #14503C;" in TOKENS
    assert "--p-green-500: #21795A;" in TOKENS


def test_no_component_wires_the_violet_scale_into_the_brand():
    offenders = []
    for f in (glob.glob("app/web/static/*.css") + glob.glob("app/web/static/quiz/*.html")
              + glob.glob("app/web/templates/*.html")
              + glob.glob("app/web/templates/partials/*.html")):
        if f.endswith("tokens.css"):
            continue
        if re.search(r"var\(--p-violet-\d+\)", open(f, encoding="utf-8").read()):
            offenders.append(f)
    assert offenders == []


def test_no_screen_hard_codes_an_identity_green():
    """A page that carries its own hex bypasses the token, so a brand change
    cannot reach it (the /quiz page shipped that way)."""
    offenders = []
    for f in (glob.glob("app/web/static/quiz/*.html") + glob.glob("app/web/templates/*.html")
              + glob.glob("app/web/templates/partials/*.html")):
        body = open(f, encoding="utf-8").read()
        if re.search(r"#14503C|#21795A|#0F3B2C", body, re.I):
            offenders.append(f)
    assert offenders == []


def test_no_screen_spells_out_a_retired_violet():
    """Blocking var(--p-violet-*) is not enough: a template can write the hex
    itself and slip past the brand change the same way /quiz once did."""
    violet = re.compile(r"#5B21B6|#6B4EF5|#8A72FF|#5A3EE0|#3B2B9E|#EFEAFE|#CDC0FF|#9B86FF|#241D3D", re.I)
    offenders = []
    for f in (glob.glob("app/web/static/*.css") + glob.glob("app/web/static/quiz/*.html")
              + glob.glob("app/web/templates/**/*.html", recursive=True)):
        # zx-tokens.css is out of scope on purpose: no template loads it (dead
        # file), and nothing is deleted here without Ahmed's explicit word.
        if f.endswith("tokens.css"):
            continue
        body = open(f, encoding="utf-8").read()
        body = re.sub(r"/\*.*?\*/", "", body, flags=re.S)
        body = re.sub(r"<!--.*?-->", "", body, flags=re.S)
        if violet.search(body):
            offenders.append(f)
    assert offenders == []


def test_the_gold_accent_layer_is_still_loaded():
    assert "Gold accent layer" in open("app/web/static/gold-accent.css", encoding="utf-8").read()
    for name in ("landing.html", "base.html", "academy.html"):
        html = open(f"app/web/templates/{name}", encoding="utf-8").read()
        assert html.count("gold-accent.css") == 1, name


def test_the_approved_slogan_text_is_kept():
    for lang in ("ar", "en"):
        loc = open(f"app/locales/{lang}.json", encoding="utf-8").read()
        assert "hero.slogan_ar" in loc and "hero.slogan_en" in loc

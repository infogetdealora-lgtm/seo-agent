"""The product identity: violet base with the gold accent (project instruction 8 Dec 2026).

The gold that breaks the violet is measured live; what a unit test can hold is
that every component reads the brand alias and no component still names the
retired green family.
"""
import glob
import re

TOKENS = open("app/web/static/tokens.css", encoding="utf-8").read()


def test_the_brand_aliases_point_at_the_violet_family():
    assert "--p-violet-700: #5B21B6;" in TOKENS
    for step in (900, 800, 700, 600, 500, 400, 300, 200, 100, 50):
        assert re.search(rf"--brand-{step}:\s+var\(--p-violet-{step}\);", TOKENS)


def test_no_component_names_the_green_family_any_more():
    offenders = []
    for f in (glob.glob("app/web/static/*.css")
              + glob.glob("app/web/templates/*.html")
              + glob.glob("app/web/templates/partials/*.html")):
        if f.endswith("tokens.css"):
            continue
        if re.search(r"var\(--p-green-\d+\)", open(f, encoding="utf-8").read()):
            offenders.append(f)
    assert offenders == []


def test_the_green_palette_is_kept_for_a_one_commit_revert():
    assert "--p-green-700: #14503C;" in TOKENS

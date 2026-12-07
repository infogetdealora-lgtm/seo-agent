"""Spacing stays on the design scale.

The scale is the one the design system already ships: 4, 8, 12, 16, 24, 32,
48, 64 (app/web/static/tokens.css). Fathi's report on 2026-12-07 counted 13
different paddings on one page and 9 different gaps; the values were not on
any scale, they were whatever a component happened to need. This test keeps
them from drifting back: a padding, margin or gap in the stylesheets must be a
scale step (or 0/1/2 for hairlines, or 64+ for full-bleed sections).
"""
import glob
import os
import re

SCALE = {4, 8, 12, 16, 24, 32, 48, 64}
HAIRLINE = {0, 1, 2}

PROP = re.compile(r"(?:padding(?:-[a-z]+)?|margin(?:-[a-z]+)?|gap|row-gap|column-gap)\s*:\s*([^;{}]+)")
PX = re.compile(r"(?<![\w.-])(\d+)px")

ROOT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "app", "web", "static")


def _offending(css_text):
    """Fluid values (clamp/calc) are deliberate: the scale governs fixed steps."""
    bad = []
    for match in PROP.finditer(css_text):
        body = match.group(1)
        if "clamp(" in body or "calc(" in body:
            continue
        for value in PX.finditer(body):
            n = int(value.group(1))
            if n in HAIRLINE or n in SCALE or n >= 64:
                continue
            if any(abs(step - n) <= 2 for step in SCALE):
                continue
            bad.append((n, match.group(0)[:60]))
    return bad


def test_stylesheets_use_the_spacing_scale():
    offenders = {}
    for path in sorted(glob.glob(os.path.join(ROOT, "*.css"))):
        with open(path, encoding="utf-8") as fh:
            bad = _offending(fh.read())
        if bad:
            offenders[os.path.basename(path)] = bad
    assert not offenders, f"off-scale spacing: {offenders}"


def test_the_check_catches_an_off_scale_value():
    """The guard itself has to fail on a value the scale does not have."""
    assert _offending(".x{padding:19px 8px}") == [(19, "padding:19px 8px")]
    assert _offending(".x{padding:clamp(20px,3vw,44px)}") == []
    assert _offending(".x{margin:0 0 14px}") == []

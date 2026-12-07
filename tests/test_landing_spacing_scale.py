"""Defect 19: one spacing scale on the landing page.

Every padding and gap on /landing comes from the shared scale in tokens.css —
4 / 8 / 12 / 16 / 24 / 48 — so the page never mixes rem, vw or fractional px
values. The measured before-state had 13 padding values and 8 gap values,
including 17.6, 51.2, 76.8 and 89.6 px from vw clamps.

Live measurement (the closing condition) is done in the browser; these tests
keep the source from drifting back.
"""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
STATIC = ROOT / "app" / "web" / "static"
LANDING = ["landing-v2.css", "landing-sections.css", "landing-fx.css"]
SCALE = {"4px", "8px", "12px", "16px", "24px", "48px"}
PROPS = ("padding", "padding-top", "padding-right", "padding-bottom",
         "padding-left", "padding-block", "padding-inline",
         "gap", "row-gap", "column-gap")
DECL = re.compile(r"\b(?:" + "|".join(PROPS) + r")\s*:\s*([^;{}]+)")


TPL = ROOT / "app" / "web" / "templates" / "landing.html"


def _sources():
    for name in LANDING:
        yield name, (STATIC / name).read_text(encoding="utf-8")
    # The page also carries an inline <style> block; its spacing is on the same
    # scale, so it is scanned the same way.
    yield "landing.html", TPL.read_text(encoding="utf-8")


def _decls():
    for name, text in _sources():
        for m in DECL.finditer(text):
            yield name, m.group(1).strip()


def test_no_landing_spacing_uses_raw_px_rem_or_viewport_units():
    bad = [(n, v) for n, v in _decls()
           if re.search(r"\d\s*(px|rem|em|vw|clamp)", v)]
    assert bad == [], bad


def test_every_landing_spacing_token_is_on_the_scale():
    used = set()
    for _, v in _decls():
        used.update(re.findall(r"--p-space-(\d+)", v))
    tokens = (STATIC / "tokens.css").read_text(encoding="utf-8")
    for step in used:
        m = re.search(r"--p-space-%s:\s*([\d.]+px)" % step, tokens)
        assert m, f"--p-space-{step} is not defined in tokens.css"
        assert m.group(1) in SCALE, f"--p-space-{step} = {m.group(1)} is off the scale"
    assert used, "the landing page should use the scale tokens"


def test_the_inline_style_block_in_the_template_uses_the_scale_too():
    text = TPL.read_text(encoding="utf-8")
    raw = [m.group(1) for m in DECL.finditer(text)
           if re.search(r"\d\s*(px|rem|em)", m.group(1))]
    assert raw == [], raw


def test_the_scale_is_declared_in_one_place():
    tokens = (STATIC / "tokens.css").read_text(encoding="utf-8")
    assert "The one spacing scale (defect 19)" in tokens
    for step, px in (("1", "4px"), ("2", "8px"), ("3", "12px"),
                     ("4", "16px"), ("5", "24px"), ("7", "48px")):
        assert re.search(r"--p-space-%s:\s*%s" % (step, re.escape(px)), tokens)

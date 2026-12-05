"""Design-system guard: a filled button always declares its own text colour.

A filled control whose text colour is inherited is how the site ended up with
dark text on dark green (1.79:1). These checks fail the build if that returns.
"""
import re
from pathlib import Path

STATIC = Path(__file__).resolve().parents[1] / "app" / "web" / "static"

FILLED = re.compile(r"(primary|zs-gold|btn-danger|btn-success|\bfilled\b)")
BANNED = ("#c084fc", "#fb7185", "#e11d48", "#be123c", "#d97706", "#65a30d")


def _rules(css: str):
    for m in re.finditer(r"([^{}]+)\{([^{}]*)\}", css):
        yield m.group(1).strip(), m.group(2)


def test_filled_buttons_declare_text_colour():
    problems = []
    for path in sorted(STATIC.glob("*.css")):
        css = path.read_text(encoding="utf-8", errors="ignore").lower()
        for selector, body in _rules(css):
            if not FILLED.search(selector):
                continue
            filled = "background:" in body or "background-image:" in body
            if filled and "color:" not in body:
                problems.append(f"{path.name}: {selector}")
    assert not problems, "filled rule without explicit color: " + "; ".join(problems)


def test_primary_button_is_white_on_accent():
    css = (STATIC / "app.css").read_text(encoding="utf-8")
    block = re.search(r"\.btn\.primary,[^{]*\{([^}]*)\}", css)
    assert block, ".btn.primary rule missing"
    rule = block.group(1)
    # white on the accent: either written out or through the one token that is
    # white (item 8 — a colour has one name; the test checks the value, not the
    # spelling)
    tokens = (STATIC / "tokens.css").read_text(encoding="utf-8")
    assert re.search(r"--p-neutral-0\s*:\s*#FFFFFF", tokens)
    assert "color: #FFFFFF" in rule or "color: var(--p-neutral-0)" in rule


def test_no_off_palette_purple_or_old_severity_hex():
    offenders = []
    for path in sorted(STATIC.glob("*.css")):
        low = path.read_text(encoding="utf-8", errors="ignore").lower()
        for hexv in BANNED:
            if hexv in low:
                offenders.append(f"{path.name}: {hexv}")
    assert not offenders, "off-palette colours: " + ", ".join(offenders)

"""One radius scale across the ZX shell: 4px for a surface, 999px for a pill.

The 2026-12-06 audit measured seven different radii on one page (4px x129,
99px x32, 50% x12, 2px x3, 24px x2, 3px x1, 999px x1) because zx-tokens.css
redefined the tokens the rest of the app already had at 4px. Two steps, and a
test so a third one cannot creep back in (item 8).
"""
import re
from pathlib import Path

STATIC = Path(__file__).resolve().parent.parent / "app" / "web" / "static"
ALLOWED = {"4px", "999px"}
TOKEN_OK = ("var(--p-radius", "var(--card-radius")


def _css(name):
    return (STATIC / name).read_text(encoding="utf-8")


def test_the_zx_radius_tokens_are_the_two_step_scale():
    found = re.findall(r"--[\w-]*radius[\w-]*\s*:\s*([^;}]+)", _css("zx-tokens.css"))
    assert found, "no radius token in zx-tokens.css"
    assert {v.strip() for v in found} <= ALLOWED, found


def test_no_radius_outside_the_scale_in_the_zx_shell():
    bad = []
    for name in ("zx-tokens.css", "zx-overview.css"):
        for m in re.finditer(r"border-radius\s*:\s*([^;}]+)", _css(name)):
            val = m.group(1).strip()
            if val in ALLOWED or val in {"0", "inherit"} or val.startswith(TOKEN_OK):
                continue
            bad.append((name, val))
    assert not bad, bad

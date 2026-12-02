#!/usr/bin/env python3
"""Generate app/web/static/z-icons.css — Zuhoor's custom icon set.

Icons are single-color SVGs applied via CSS mask-image, so every glyph takes
its color from `background` (currentColor by default). One design language:
24x24 grid, 1.9px round strokes, and a signature four-point petal spark on
several glyphs (Zuhoor = "emergence/appearance").
"""
from urllib.parse import quote

W = "1.9"
HEAD = (
    "<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24' fill='none' "
    f"stroke='black' stroke-width='{W}' stroke-linecap='round' stroke-linejoin='round'>"
)

def svg(*parts):
    return HEAD + "".join(parts) + "</svg>"

# signature spark (four-point petal star), filled
def spark(cx=18.6, cy=4.9, s=1.0):
    # star centered at cx,cy, arm length 3.2*s, waist 0.9*s
    a, b = 3.2 * s, 0.95 * s
    d = (f"M{cx} {cy - a}L{cx + b * .55:.2f} {cy - b * .55:.2f} {cx + a} {cy}"
         f"L{cx + b * .55:.2f} {cy + b * .55:.2f} {cx} {cy + a}"
         f"L{cx - b * .55:.2f} {cy + b * .55:.2f} {cx - a} {cy}"
         f"L{cx - b * .55:.2f} {cy - b * .55:.2f}Z")
    return f"<path fill='black' stroke='none' d='{d}'/>"

def dot(cx, cy, r=1.1):
    return f"<circle cx='{cx}' cy='{cy}' r='{r}' fill='black' stroke='none'/>"

ICONS = {
    # brand mark: an eye with three petal lashes (visibility / "zuhoor")
    "eye": svg(
        "<path d='M2.8 12.4S6.3 6.8 12 6.8s9.2 5.6 9.2 5.6-3.5 5.6-9.2 5.6-9.2-5.6-9.2-5.6Z'/>",
        "<circle cx='12' cy='12.4' r='2.7'/>",
        "<path d='M8.4 3.2l.6 1.4M12 2.4v1.6M15.6 3.2l-.6 1.4'/>"),
    # scan/crawl: magnifier + spark
    "scan": svg(
        "<circle cx='10.6' cy='11' r='6.4'/>",
        "<path d='M15.4 15.8 20 20.4'/>",
        spark(18.9, 4.2, .9)),
    # dashboard: gauge with needle, hub and ticks
    "gauge": svg(
        "<path d='M4.4 15.8a7.7 7.7 0 1 1 15.2 0'/>",
        "<path d='M12 15.6l3.5-4'/>",
        "<path d='M12 5.4v1.6M6.4 8.2l1.2 1.2M17.6 8.2l-1.2 1.2'/>",
        dot(12, 15.6, 1.25)),
    # connections: interlocking links
    "link": svg(
        "<path d='M9.8 14.2a3.8 3.8 0 0 0 5.4.3l2.4-2.4a3.8 3.8 0 0 0-5.4-5.4l-1.2 1.2'/>",
        "<path d='M14.2 9.8a3.8 3.8 0 0 0-5.4-.3l-2.4 2.4a3.8 3.8 0 0 0 5.4 5.4l1.2-1.2'/>"),
    # report: document, folded corner, pulse line inside
    "report": svg(
        "<path d='M7 3.6h6.8l4.7 4.7v11a1.7 1.7 0 0 1-1.7 1.7H7a1.7 1.7 0 0 1-1.7-1.7V5.3A1.7 1.7 0 0 1 7 3.6Z'/>",
        "<path d='M13.8 3.6v4.7h4.7'/>",
        "<path d='M8.4 15.8l1.9-2.7 1.7 3.4 1.9-2.3 1.3 1.2'/>"),
    # smart queries: chat bubble with the petal spark inside
    "spark": svg(
        "<rect x='3.6' y='4.4' width='16.8' height='11.4' rx='3'/>",
        "<path d='M8.4 15.8v3.8l4-3.8'/>",
        spark(12, 10, 1.05)),
    # pdf download: document + down arrow
    "pdf": svg(
        "<path d='M7 3.6h6.8l4.7 4.7v11a1.7 1.7 0 0 1-1.7 1.7H7a1.7 1.7 0 0 1-1.7-1.7V5.3A1.7 1.7 0 0 1 7 3.6Z'/>",
        "<path d='M13.8 3.6v4.7h4.7'/>",
        "<path d='M12 11.2v4.8M9.9 14.1l2.1 2.1 2.1-2.1'/>"),
    # projects: folder + spark
    "folder": svg(
        "<path d='M3.8 7.8a2 2 0 0 1 2-2h3.4L11.4 8h6.8a2 2 0 0 1 2 2v7.2a2 2 0 0 1-2 2H5.8a2 2 0 0 1-2-2Z'/>",
        spark(18.4, 3.6, .8)),
    # plan / upgrade: gem (the gold of the set)
    "gem": svg(
        "<path d='M7.2 4.2h9.6L20.5 9.2 12 20.2 3.5 9.2Z'/>",
        "<path d='M3.5 9.2h17M7.2 4.2l2.6 5h4.4l2.6-5M9.8 9.2 12 20.2 14.2 9.2'/>"),
    # rocket: rounded body, petal flame
    "rocket": svg(
        "<path d='M12 2.8c2.8 2 4.3 5.3 4.3 8.7l-1.9 2h-4.8l-1.9-2C7.7 8.1 9.2 4.8 12 2.8Z'/>",
        "<circle cx='12' cy='9.4' r='1.6'/>",
        "<path d='M9.6 13.6 7.2 16.5M14.4 13.6l2.4 2.9'/>",
        "<path d='M12 21.2c-1-.9-1.5-2-1.5-3.3h3c0 1.3-.5 2.4-1.5 3.3Z'/>"),
    # site / globe
    "globe": svg(
        "<circle cx='12' cy='12' r='8.2'/>",
        "<path d='M3.8 12h16.4'/>",
        "<path d='M12 3.8c2.3 2.2 3.5 5 3.5 8.2s-1.2 6-3.5 8.2c-2.3-2.2-3.5-5-3.5-8.2S9.7 6 12 3.8Z'/>"),
    "check": svg("<path d='M4.8 12.8l4.6 4.6L19.2 7'/>"),
    "x": svg("<path d='M6 6l12 12M18 6 6 18'/>"),
    "clock": svg(
        "<circle cx='12' cy='12' r='8.2'/>",
        "<path d='M12 7.4V12l3.2 2'/>"),
    "warn": svg(
        "<path d='M12 4.2 21 19.4H3Z'/>",
        "<path d='M12 9.6v4.6'/>",
        dot(12, 16.6, 1.0)),
    "lock": svg(
        "<rect x='5.6' y='10.6' width='12.8' height='9.2' rx='2.2'/>",
        "<path d='M8.8 10.6V8a3.2 3.2 0 0 1 6.4 0v2.6'/>",
        dot(12, 15.2, 1.1)),
    # chat with dots (queries feature row)
    "chat": svg(
        "<path d='M4.2 7a3 3 0 0 1 3-3h9.6a3 3 0 0 1 3 3v6.4a3 3 0 0 1-3 3H9.4l-4.4 3.6a.6.6 0 0 1-.9-.5Z'/>",
        dot(8.6, 10.2, 1.0), dot(12, 10.2, 1.0), dot(15.4, 10.2, 1.0)),
    # calendar + check (weekly tasks)
    "cal": svg(
        "<rect x='4' y='5.4' width='16' height='15' rx='2.4'/>",
        "<path d='M4 10.2h16M8.6 3.4v3.6M15.4 3.4v3.6'/>",
        "<path d='M9.2 15.2l2 2 3.6-3.8'/>"),
    # google search console: magnifier with bars inside
    "gsc": svg(
        "<circle cx='10.6' cy='10.6' r='6.4'/>",
        "<path d='M15.4 15.4 20 20'/>",
        "<path d='M8.2 11.6v1.8M10.6 9.8v3.6M13 8v5.4'/>"),
    # health: shield with pulse
    "shield": svg(
        "<path d='M12 3.2l6.8 2.6v5.2c0 4.4-2.9 7.4-6.8 9-3.9-1.6-6.8-4.6-6.8-9V5.8Z'/>",
        "<path d='M8.2 11.8h2l1.4-2.8 1.8 4.6 1.4-1.8h1.6'/>"),
    # settings: sliders
    # delete: trash can with lid and handle
    "trash": svg(
        "<path d='M4 7h16'/>",
        "<path d='M9.4 7V5.3a1.6 1.6 0 0 1 1.6-1.6h2a1.6 1.6 0 0 1 1.6 1.6V7'/>",
        "<path d='M5.8 7l.9 11.5a2 2 0 0 0 2 1.8h6.6a2 2 0 0 0 2-1.8L18.2 7'/>",
        "<path d='M10 11v5.4M14 11v5.4'/>"),
    "sliders": svg(
        "<path d='M4.6 7h14.8M4.6 12h14.8M4.6 17h14.8'/>",
        dot(9.4, 7, 1.8), dot(15, 12, 1.8), dot(8, 17, 1.8)),
}

CSS = """/* Zuhoor custom icon set (generated by scripts/gen_zicons.py - do not hand-edit).
   Mask-image glyphs: an icon always takes its color from `background`
   (currentColor by default). Usage: <i class="zi zi-scan"></i> */

.zi{
  display:inline-block;width:22px;height:22px;flex:none;vertical-align:-4px;
  background:currentColor;
  -webkit-mask-repeat:no-repeat;mask-repeat:no-repeat;
  -webkit-mask-position:center;mask-position:center;
  -webkit-mask-size:contain;mask-size:contain;
}
"""

def main():
    out = [CSS]
    for name, body in ICONS.items():
        uri = quote(body, safe="':/()=,.")
        out.append(f".zi-{name}{{-webkit-mask-image:url(\"data:image/svg+xml,{uri}\");"
                   f"mask-image:url(\"data:image/svg+xml,{uri}\");}}")
    css = "\n".join(out) + "\n"
    path = "app/web/static/z-icons.css"
    with open(path, "w", encoding="utf-8") as f:
        f.write(css)
    print(f"wrote {path}: {len(ICONS)} icons, {len(css)} bytes")

if __name__ == "__main__":
    main()

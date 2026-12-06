"""Visual checks: what the rendered page looks like, judged from measurements.

The rules are pure functions over the facts measure.py returned, so every one
of them is tested without a browser and every threshold is visible here. Each
finding carries the three things a person needs to believe it and fix it: the
selector, the measured value, and the limit it crossed.

False positives cost more than missing items, so a rule only fires on a fact
that was measured honestly: text over a photo or a gradient is skipped (no
background to compare against), a container whose children are not laid out in
rows is skipped, a colour family needs the site to declare a palette before it
says anything at all.
"""
import colorsys
import re

from app.core.audit.base import Check, register

# ---------------------------------------------------------------- helpers
HEX_RE = re.compile(r"^#[0-9a-f]{6}$")


def _rgb(h: str):
    h = (h or "").strip().lower()
    if not HEX_RE.match(h):
        return None
    return tuple(int(h[i:i + 2], 16) for i in (1, 3, 5))


def _lum(h: str) -> float | None:
    rgb = _rgb(h)
    if rgb is None:
        return None
    parts = []
    for v in rgb:
        c = v / 255.0
        parts.append(c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4)
    return 0.2126 * parts[0] + 0.7152 * parts[1] + 0.0722 * parts[2]


def contrast(a: str, b: str) -> float | None:
    la, lb = _lum(a), _lum(b)
    if la is None or lb is None:
        return None
    hi, lo = max(la, lb), min(la, lb)
    return round((hi + 0.05) / (lo + 0.05), 2)


def _distance(a: str, b: str) -> float:
    ra, rb = _rgb(a), _rgb(b)
    if ra is None or rb is None:
        return 999.0
    return round(sum((x - y) ** 2 for x, y in zip(ra, rb)) ** 0.5, 1)


def _sat_light(h: str):
    rgb = _rgb(h)
    if rgb is None:
        return 0.0, 0.0
    r, g, b = (v / 255.0 for v in rgb)
    hh, ll, ss = colorsys.rgb_to_hls(r, g, b)
    return ss, ll


def _hue(h: str) -> float | None:
    rgb = _rgb(h)
    if rgb is None:
        return None
    r, g, b = (v / 255.0 for v in rgb)
    hh, ll, ss = colorsys.rgb_to_hls(r, g, b)
    return hh * 360.0


def _hue_gap(a: str, b: str) -> float:
    """Degrees between two hues, 0-180."""
    ha, hb = _hue(a), _hue(b)
    if ha is None or hb is None:
        return 999.0
    d = abs(ha - hb) % 360.0
    return min(d, 360.0 - d)


def _is_large(fs: float, fw: int) -> bool:
    """WCAG 'large text': 18pt (24px), or 14pt (18.66px) when bold."""
    return fs >= 24 or (fs >= 18.66 and fw >= 700)


def _short(sel: str, n: int = 120) -> str:
    return (sel or "")[:n]


# ------------------------------------------------------------- overflow
def _under(idx, marked: set, els: list) -> bool:
    """True when this element or one of its ancestors is already reported."""
    guard = 0
    while idx is not None and idx >= 0 and idx < len(els) and guard < 60:
        if idx in marked:
            return True
        idx = els[idx].get("p")
        guard += 1
    return False


def overflow_findings(m: dict) -> list[dict]:
    vw = m.get("vw") or 0
    els = [e for e in (m.get("els") or []) if e]
    # a box inside a horizontal scroller, or moved by a transform, is off the
    # edge on purpose (a comparison table, a carousel, a reveal animation):
    # geometry there says nothing about the layout
    live = [(i, e) for i, e in enumerate(els)
            if not e.get("scrollAnc") and not e.get("transformed")]
    found = []

    # a box that hides content it cannot fit: the content is gone, not scrollable.
    # A track holding several children and much wider than its box is a slider:
    # clipping it is the point, so it is not called a defect.
    clipped = set()
    for i, e in live:
        cw, sw = e.get("cw") or 0, e.get("sw") or 0
        if cw <= 0 or sw <= cw + 2:
            continue
        if (e.get("ox") or "") not in ("hidden", "clip"):
            continue
        if (e.get("kids") or 0) < 1:
            continue
        if sw > cw * 1.6 and (e.get("kids") or 0) >= 3:
            continue        # a slider track, not a broken box
        clipped.add(i)
        wide = sw > cw * 1.6
        found.append({"check_id": "vis_clipped_container", "selector": _short(e["sel"]),
                      "value": f"content {sw}px in a {cw}px box",
                      "threshold": "content fits the box",
                      "severity": "low" if wide else None,
                      "extra": {"tag": e.get("tag"), "overflow_x": e.get("ox"),
                                "ratio": round(sw / cw, 2) if cw else None}})

    # a fixed pixel width wider than the screen can only be cut or scrolled.
    # Inside a container already named for clipping it is the same defect.
    fixed = set()
    for i, e in live:
        if _under(i, clipped, els):
            continue
        w = e.get("wpx")
        if w and w > vw + 1:
            fixed.add(i)
            found.append({"check_id": "vis_fixed_width", "selector": _short(e["sel"]),
                          "value": f"width {int(w)}px", "threshold": f"viewport {vw}px",
                          "extra": {"tag": e.get("tag")}})

    # an element that starts left of the screen or ends right of it, and is
    # partly visible: a box parked fully off-screen is hidden on purpose (an
    # off-canvas menu, a screen-reader-only block), not cut.
    for i, e in live:
        if i in fixed or _under(i, clipped, els):
            continue
        x, y, w, h = e.get("r") or [0, 0, 0, 0]
        if w <= 0 or h <= 0:
            continue
        if x + w > vw + 1 and x < vw:
            found.append({"check_id": "vis_overflow_right", "selector": _short(e["sel"]),
                          "value": f"right edge {x + w}px", "threshold": f"viewport {vw}px",
                          "extra": {"tag": e.get("tag"), "left": x, "width": w}})
        elif x < -1 and x + w > 0:
            found.append({"check_id": "vis_overflow_left", "selector": _short(e["sel"]),
                          "value": f"left edge {x}px", "threshold": "0px",
                          "extra": {"tag": e.get("tag"), "width": w}})

    # page-level scroll: the symptom a visitor feels. Only claimed when an
    # element above explains it, so a transform's overflow is never called a
    # layout defect.
    scroll = m.get("scrollWidth") or 0
    if scroll > vw + 1 and found:
        widest = None
        for e in els:
            x, y, w, h = e.get("r") or [0, 0, 0, 0]
            if w and (x + w > vw + 1 or x < -1) and (widest is None or w > widest[1]):
                widest = (e.get("sel"), w)
        found.append({"check_id": "vis_page_hscroll", "selector": "html",
                      "value": f"document {scroll}px wide",
                      "threshold": f"viewport {vw}px",
                      "extra": {"widest_element": _short(widest[0]) if widest else None,
                                "widest_width": widest[1] if widest else None}})
    return found


# ------------------------------------------------------------- contrast
def contrast_findings(m: dict) -> list[dict]:
    """One finding per colour pair, not per element: twenty paragraphs in the
    same unreadable grey are one defect to fix, and the report should say so."""
    merged: dict[tuple, dict] = {}
    order: list[tuple] = []

    def add(f: dict, key: tuple) -> None:
        if key in merged:
            merged[key]["extra"]["elements"] += 1
            return
        f["extra"] = {**(f.get("extra") or {}), "elements": 1}
        merged[key] = f
        order.append(key)

    for t in (m.get("texts") or []):
        if not t.get("measurable") or not t.get("bg"):
            continue          # photo or gradient behind the text: not measured
        ratio = contrast(t.get("color", ""), t["bg"])
        if ratio is None:
            continue
        pair = (t.get("color"), t["bg"])
        if t.get("placeholder"):
            if ratio < 4.5:
                add({"check_id": "vis_contrast_placeholder", "selector": _short(t["sel"]),
                     "value": f"{ratio}:1 ({t.get('color')} on {t['bg']})",
                     "threshold": "4.5:1", "extra": {"text": t.get("text")}},
                    ("vis_contrast_placeholder",) + pair)
            continue
        if _is_large(t.get("fs") or 0, t.get("fw") or 400):
            if ratio < 3.0:
                add({"check_id": "vis_contrast_large", "selector": _short(t["sel"]),
                     "value": f"{ratio}:1 ({t.get('color')} on {t['bg']})",
                     "threshold": "3:1 for large text",
                     "extra": {"text": t.get("text"),
                               "font": f"{round(t.get('fs') or 0)}px/{t.get('fw')}"}},
                    ("vis_contrast_large",) + pair)
        elif ratio < 4.5:
            add({"check_id": "vis_contrast_text", "selector": _short(t["sel"]),
                 "value": f"{ratio}:1 ({t.get('color')} on {t['bg']})",
                 "threshold": "4.5:1",
                 "extra": {"text": t.get("text"),
                           "font": f"{round(t.get('fs') or 0)}px/{t.get('fw')}"}},
                ("vis_contrast_text",) + pair)
        # a link inside a sentence has to be told apart by more than colour
        if t.get("link") and (t.get("deco") or "none") == "none" and t.get("pcolor"):
            gap = contrast(t.get("color", ""), t["pcolor"])
            if gap is not None and gap < 3.0:
                add({"check_id": "vis_contrast_link", "selector": _short(t["sel"]),
                     "value": f"{gap}:1 against the text around it",
                     "threshold": "3:1 or an underline",
                     "extra": {"text": t.get("text"), "link": t.get("color"),
                               "body": t.get("pcolor")}},
                    ("vis_contrast_link", t.get("color"), t.get("pcolor")))
    return [merged[k] for k in order]


# ----------------------------------------------------------------- grid
def _rows_of(boxes: list[dict]) -> list[list[dict]]:
    rows: list[list[dict]] = []
    for b in sorted(boxes, key=lambda z: (z["y"], z["x"])):
        if rows and abs(rows[-1][0]["y"] - b["y"]) <= 3:
            rows[-1].append(b)
        else:
            rows.append([b])
    return [sorted(r, key=lambda z: z["x"]) for r in rows]


def grid_findings(m: dict) -> list[dict]:
    """Only a grid declares its columns, so an uneven width or a stray gap there
    is a real break. A flex row sizes its children by content (chips, tags,
    buttons) and spreads them on purpose, so it is left alone."""
    found = []
    for row in (m.get("rows") or []):
        if (row.get("disp") or "") != "grid":
            continue
        kids = row.get("kids") or []
        if len(kids) < 4:
            continue
        rows = _rows_of(kids)
        multi = [r for r in rows if len(r) >= 2]
        if not multi:
            continue
        for r in multi:
            widths = [k["w"] for k in r]
            if max(widths) - min(widths) > 8:
                found.append({"check_id": "vis_grid_uneven", "selector": _short(row["sel"]),
                              "value": f"widths {sorted(widths)}",
                              "threshold": "8px maximum difference in one row",
                              "extra": {"row": rows.index(r), "items": len(r),
                                        "display": row.get("disp")}})
            gaps = [r[i + 1]["x"] - (r[i]["x"] + r[i]["w"]) for i in range(len(r) - 1)]
            if len(gaps) >= 2 and max(gaps) - min(gaps) > 4:
                found.append({"check_id": "vis_grid_gap", "selector": _short(row["sel"]),
                              "value": f"gaps {gaps}",
                              "threshold": "4px maximum difference in one row",
                              "extra": {"row": rows.index(r), "items": len(r)}})
        if len(rows) >= 2 and len(rows[-1]) == 1 and len(multi[0]) >= 2:
            found.append({"check_id": "vis_grid_orphan", "selector": _short(row["sel"]),
                          "value": f"{len(rows[-1])} item in the last row of {len(rows)}",
                          "threshold": "a full last row",
                          "extra": {"rows": [len(r) for r in rows]}})
    return found


# ----------------------------------------------------------------- clip
def clip_findings(m: dict) -> list[dict]:
    found = []
    for t in (m.get("texts") or []):
        c = t.get("clip")
        if not c:
            continue
        chars = t.get("chars") or 0
        if chars < 4:
            continue
        if c.get("clamp") and (c.get("sh") or 0) > (c.get("ch") or 0) + 2:
            found.append({"check_id": "vis_clip_line_clamp", "selector": _short(t["sel"]),
                          "value": f"{c.get('sh')}px of text in a {c.get('ch')}px box "
                                   f"(line-clamp {c.get('clamp')})",
                          "threshold": "the whole text visible",
                          "extra": {"text": t.get("text")}})
            continue
        if (c.get("oy") or "") in ("hidden", "clip") and (c.get("sh") or 0) > (c.get("ch") or 0) + 2:
            found.append({"check_id": "vis_clip_vertical", "selector": _short(t["sel"]),
                          "value": f"{c.get('sh')}px of text in a {c.get('ch')}px box",
                          "threshold": "the whole text visible",
                          "extra": {"text": t.get("text"), "overflow_y": c.get("oy")}})
            continue
        cut = (c.get("sw") or 0) > (c.get("cw") or 0) + 2
        if cut and (c.get("ell") or c.get("nowrap")) and (c.get("ox") or "") in ("hidden", "clip"):
            found.append({"check_id": "vis_clip_ellipsis", "selector": _short(t["sel"]),
                          "value": f"{c.get('sw')}px of text in a {c.get('cw')}px box"
                                   + (" with an ellipsis" if c.get("ell") else ""),
                          "threshold": "the whole text visible",
                          "extra": {"text": t.get("text"), "chars": chars}})
    return found


# --------------------------------------------------------- brand colours
def _palette(m: dict) -> list[str]:
    p = m.get("palette") or {}
    out = []
    if p.get("theme"):
        out.append(p["theme"])
    for h in (p.get("vars") or []):
        if h not in out:
            out.append(h)
    return out


def brand_findings(m: dict) -> list[dict]:
    palette = _palette(m)
    if not palette:
        return []          # the site declares no palette: say nothing about it
    use = m.get("colorUse") or {}
    accents = []
    for h, n in use.items():
        s, l = _sat_light(h)
        # a neutral ramp is not a brand colour: greys and near-greys are how
        # every design paints text, borders and surfaces
        if s < 0.45 or not (0.15 < l < 0.88):
            continue
        if n < 5:
            continue
        accents.append((h, n))
    accents.sort(key=lambda z: -z[1])
    found = []
    for h, n in accents:
        near = min(palette, key=lambda p: _distance(h, p))
        d = _distance(h, near)
        # a tint or a shade of the brand colour is the same hue: the design
        # system is using its own colour, not a foreign one
        if d > 60 and _hue_gap(h, near) > 20:
            found.append({"check_id": "vis_brand_off_color", "selector": "page",
                          "value": f"{h} used {n} times, {d} away from {near} "
                                   f"({round(_hue_gap(h, near))} deg off its hue)",
                          "threshold": "inside the declared palette",
                          "extra": {"color": h, "count": n, "nearest": near,
                                    "palette": palette}})
    # accents are counted by hue family, not by hex: five greens are one accent
    families: dict[int, list] = {}
    for h, n in accents:
        hue = _hue(h)
        if hue is None:
            continue
        families.setdefault(int(hue // 30), []).append((h, n))
    if len(families) > 3:
        reps = [max(v, key=lambda z: z[1]) for v in families.values()]
        reps.sort(key=lambda z: -z[1])
        found.append({"check_id": "vis_brand_many_accents", "selector": "page",
                      "value": f"{len(families)} accent hue families: "
                               + ", ".join(f"{h} x{n}" for h, n in reps[:6]),
                      "threshold": "3 accent colours",
                      "extra": {"colors": [h for h, _ in reps], "palette": palette}})
    return found


# ------------------------------------------------- accessibility (R257)
# WCAG 2.4.4: link text that names nothing tells the reader nothing. The list
# is deliberately small: only the phrases that genuinely carry no destination,
# in the two languages this product reads.
GENERIC_LINK = {
    "اضغط هنا", "هنا", "اضغط", "المزيد", "اقرأ المزيد", "اقرا المزيد", "تفاصيل",
    "اعرف أكثر", "اعرف اكثر", "شاهد", "شاهد المزيد", "قراءة المزيد", "للمزيد",
    "click here", "here", "read more", "more", "learn more", "details",
    "this link", "link", "see more", "view more", "continue reading",
}
# WCAG 2.5.8: 24 by 24 CSS pixels is the minimum, with the spacing exception
# and the inline-link exception. A target smaller than that is a finding.
MIN_TARGET_PX = 24


def a11y_findings(m: dict) -> list[dict]:
    """Keyboard focus, link purpose and touch targets, from measured facts."""
    a11y = m.get("a11y") or {}
    out: list[dict] = []

    # 2.4.7 -- only judged where it was actually measured (desktop widths).
    focus = a11y.get("focus") or []
    for f in focus:
        if f.get("indicator"):
            continue
        out.append({"check_id": "vis_focus_missing", "selector": f.get("sel"),
                    "value": f.get("text") or f.get("tag") or "",
                    "threshold": "visible focus indicator",
                    "extra": {"element": f.get("tag") or ""}})

    # 2.4.4 -- the words of the link, or its accessible name. A link inside a
    # sentence is judged with its context (WCAG 2.4.4), so a bare "هنا" there is
    # the sentence's business, not a defect.
    for a in a11y.get("links") or []:
        if a.get("inline"):
            continue
        text = (a.get("text") or "").strip()
        name = (a.get("aria") or a.get("title") or a.get("imgAlt") or "").strip()
        if name:                       # an accessible name is a purpose
            continue
        if not text:
            out.append({"check_id": "vis_link_purpose", "selector": a.get("sel"),
                        "value": "(no text)", "threshold": "link text or label",
                        "extra": {"href": a.get("href") or "", "empty": True}})
            continue
        if text.lower().strip(" .:!?…") in GENERIC_LINK:
            out.append({"check_id": "vis_link_purpose", "selector": a.get("sel"),
                        "value": text[:60], "threshold": "link text names a destination",
                        "extra": {"href": a.get("href") or ""}})

    # 2.5.8 -- phones only, and inline links in a sentence are exempt.
    for t in a11y.get("targets") or []:
        if t.get("inlineLink"):
            continue
        w, h = int(t.get("w") or 0), int(t.get("h") or 0)
        if w <= 0 or h <= 0:
            continue
        # The spacing exception: a target with a clear 24px circle around it
        # passes however small it is, which is what keeps a tidy icon row from
        # being reported as a defect.
        if not t.get("crowded"):
            continue
        if w < MIN_TARGET_PX or h < MIN_TARGET_PX:
            out.append({"check_id": "vis_touch_small", "selector": t.get("sel"),
                        "value": f"{w}x{h}", "threshold": f"{MIN_TARGET_PX}x{MIN_TARGET_PX}",
                        "extra": {"text": (t.get("text") or "")[:40]}})
    return out


def findings(m: dict) -> list[dict]:
    """Every finding for one viewport of one page."""
    out = []
    for part in (overflow_findings(m), contrast_findings(m),
                 grid_findings(m), clip_findings(m), brand_findings(m),
                 a11y_findings(m)):
        out.extend(part)
    return out


# ------------------------------------------------------------- registry
def _none(ctx):
    """Visual checks are measured in a browser, not over saved HTML: the audit
    loop never calls them, and the report still gets their titles and fixes."""
    return []


CHECKS = [
    # 1. overflow / horizontal scroll
    Check("vis_page_hscroll", "medium", "سكرول أفقي في الصفحة", "The page scrolls sideways",
          "الصفحة أوسع من الشاشة، فالزائر يمرر أفقيًا ليرى الباقي، وعلى الموبايل يبدو التصميم مقطوعًا.",
          "The document is wider than the screen: visitors scroll sideways and the design looks cut on phones.",
          "اجعل عرض الحاويات نسبيًا (100%) وشغّل overflow-x: hidden على body.",
          "Use fluid widths (100%) and set overflow-x: hidden on body.", _none),
    Check("vis_overflow_right", "medium", "عنصر خارج الشاشة يمينًا", "An element runs past the right edge",
          "عنصر مرسوم يتجاوز حد الشاشة يمينًا، فجزء منه لا يُرى ويسبب سكرولًا أفقيًا.",
          "A rendered element extends past the right edge of the screen, hiding part of it and adding sideways scroll.",
          "قلل العرض أو استخدم max-width: 100% مع box-sizing: border-box.",
          "Reduce the width, or use max-width: 100% with box-sizing: border-box.", _none),
    Check("vis_overflow_left", "medium", "عنصر خارج الشاشة يسارًا", "An element starts off the left edge",
          "عنصر يبدأ خارج الشاشة يسارًا، فبدايته مقطوعة (شائع مع الهوامش السالبة).",
          "An element starts left of the screen, so its beginning is cut (common with negative margins).",
          "أزل الهامش السالب أو أضف مساحة كافية حول العنصر.",
          "Remove the negative margin, or give the element room inside its container.", _none),
    Check("vis_fixed_width", "medium", "عرض ثابت أوسع من الشاشة", "Fixed width wider than the screen",
          "عنصر بعرض ثابت بالبكسل أوسع من الشاشة، فلا يمكن أن يتسع لها على الموبايل.",
          "An element has a fixed pixel width wider than the screen, so it cannot fit on a phone.",
          "استبدل العرض الثابت بعرض نسبي أو max-width: 100%.",
          "Replace the fixed width with a fluid width or max-width: 100%.", _none),
    Check("vis_clipped_container", "medium", "حاوية تقص محتواها", "A container hides its content",
          "حاوية بـoverflow مخفي ومحتواها أوسع منها، فالمحتوى مقطوع ولا يمكن الوصول إليه.",
          "A container with hidden overflow holds content wider than itself: the content is cut and unreachable.",
          "اسمح بالالتفاف أو التمرير، أو كبّر الحاوية لتسع المحتوى.",
          "Let the content wrap or scroll, or widen the container to fit it.", _none),

    # 2. contrast
    Check("vis_contrast_text", "high", "تباين ضعيف في نص", "Low contrast text",
          "لون النص قريب جدًا من لون الخلفية، فالنص صعب القراءة خصوصًا في الشمس وعلى شاشات الموبايل.",
          "The text colour is too close to its background: hard to read, especially outdoors and on phones.",
          "ارفع التباين لـ4.5:1 على الأقل بين لون النص والخلفية.",
          "Raise the contrast to at least 4.5:1 between text and background.", _none),
    Check("vis_contrast_large", "medium", "تباين ضعيف في نص كبير", "Low contrast in large text",
          "العناوين الكبيرة تحتاج 3:1 على الأقل، والنص الحالي أقل من ذلك.",
          "Large text still needs at least 3:1 contrast; this text is below it.",
          "غامق لون النص أو افتح الخلفية حتى يصل التباين لـ3:1.",
          "Darken the text or lighten the background until contrast reaches 3:1.", _none),
    Check("vis_contrast_placeholder", "low", "تباين ضعيف في نص الحقل", "Low contrast placeholder",
          "نص العنصر النائب داخل الحقول باهت لدرجة يصعب قراءته، فيدخل الزائر بياناته بالتخمين.",
          "Placeholder text inside fields is too faint to read, so visitors guess what to type.",
          "اجعل لون الـplaceholder بتباين 4.5:1 مع خلفية الحقل.",
          "Give the placeholder colour 4.5:1 contrast against the field background.", _none),
    Check("vis_contrast_link", "low", "رابط غير مميز عن النص", "Link not distinguishable",
          "الرابط داخل فقرة بنفس لون النص وبدون خط تحت، فلا يُعرف أنه رابط إلا بالمرور عليه.",
          "A link inside a paragraph has the same colour as the text and no underline: nothing marks it as a link.",
          "أضف text-decoration: underline أو لونًا يفرق عن النص بفارق 3:1.",
          "Add text-decoration: underline, or a colour that differs from the text by 3:1.", _none),

    # 3. grid
    Check("vis_grid_uneven", "low", "أعمدة غير متساوية", "Uneven columns in one row",
          "عناصر الصف الواحد بعروض مختلفة، فالشبكة تبدو مائلة وغير محسوبة.",
          "Items in the same row have different widths, so the grid looks off and unplanned.",
          "استخدم grid-template-columns: repeat(n, 1fr) أو flex: 1 لعناصر الصف.",
          "Use grid-template-columns: repeat(n, 1fr), or flex: 1 on the row's items.", _none),
    Check("vis_grid_gap", "low", "مسافات غير متساوية", "Uneven gaps between items",
          "المسافات بين عناصر الصف الواحد مختلفة، فالصف يبدو مبعوجًا.",
          "The gaps between items in one row differ, so the row looks crooked.",
          "استخدم gap موحّدًا على الحاوية بدل هوامش فردية.",
          "Use one gap on the container instead of per-item margins.", _none),
    Check("vis_grid_orphan", "low", "عنصر وحيد في آخر صف", "One item alone in the last row",
          "آخر صف فيه عنصر واحد فقط بعد صفوف كاملة، فالشبكة تبدو ناقصة.",
          "The last row holds a single item after full rows, so the grid looks unfinished.",
          "اضبط عدد الأعمدة أو أضف عنصرًا/وسّع الأخير ليكمل الصف.",
          "Adjust the column count, or let the last item fill the row.", _none),

    # 4. text clipping
    Check("vis_clip_ellipsis", "medium", "نص مقطوع بثلاث نقط", "Text cut with an ellipsis",
          "نص مهم مقصوص بثلاث نقط داخل سطر واحد، فالزائر لا يقرأ آخره.",
          "Text is cut with an ellipsis inside one line, so visitors never read the end of it.",
          "اسمح بالالتفاف (white-space: normal) أو زوّد مساحة العنصر.",
          "Let the text wrap (white-space: normal), or give the element more room.", _none),
    Check("vis_clip_vertical", "medium", "نص مقطوع رأسيًا", "Text cut vertically",
          "ارتفاع العنصر أقل من نصه وoverflow مخفي، فآخر سطور النص مختفية.",
          "The element is shorter than its text and hides the overflow, so the last lines disappear.",
          "شيل الارتفاع الثابت أو خلّي overflow ظاهرًا.",
          "Remove the fixed height, or let the overflow show.", _none),
    Check("vis_clip_line_clamp", "medium", "نص مقصوص بـline-clamp", "Text clamped by line-clamp",
          "النص محدود بعدد سطور وبيعته أطول من كده، فالباقي مقطوع بلا مؤشر.",
          "The text is clamped to a number of lines and the real text is longer, so the rest is cut with no cue.",
          "زوّد عدد السطور أو أضف «اقرأ المزيد» يكشف الباقي.",
          "Raise the line count, or add a \"read more\" that reveals the rest.", _none),

    # 5. brand colours
    Check("vis_brand_off_color", "low", "لون خارج هوية العلامة", "Colour outside the brand palette",
          "لون مشبع مستخدم كتير وبعيد عن ألوان الهوية المعلنة، فالصفحة تفقد اتساقها البصري.",
          "A saturated colour is used repeatedly and sits far from the declared brand colours, so the page loses visual consistency.",
          "استبدله بلون من الهوية أو أضفه رسميًا للهوية.",
          "Replace it with a brand colour, or add it to the brand palette on purpose.", _none),
    Check("vis_brand_many_accents", "low", "ألوان أساسية أكتر من اللازم", "Too many accent colours",
          "الصفحة تستخدم أكتر من ثلاثة ألوان مشبعة، فالعين ما تعرفش إيه الأهم.",
          "The page uses more than three saturated colours, so nothing reads as the priority.",
          "اختار لونًا أساسيًا واحدًا ولونًا ثانويًا، والباقي درجات رمادية.",
          "Pick one primary and one secondary colour; keep the rest neutral.", _none),

    # 6. accessibility (WCAG 2.2 A/AA -- R257, R258, R259)
    Check("vis_focus_missing", "medium", "مفيش مؤشر تركيز ظاهر", "No visible focus indicator",
          "عنصر قابل للتركيز (رابط أو زر أو حقل) ما بيتغيرش شكله لما يوصل له التركيز بالكيبورد، "
          "فمستخدم الكيبورد ما بيعرفش هو فين. دي WCAG 2.4.7 (مستوى AA) وبتخلي الموقع غير قابل للاستخدام بالكيبورد.",
          "A focusable element (link, button or field) looks identical once keyboard focus lands on it, so a keyboard user cannot tell where they are. "
          "This is WCAG 2.4.7 (level AA) and makes the site unusable without a mouse.",
          "أضف مؤشر تركيز واضح: outline بسماكة 2px على الأقل، أو تغيير لون/حدود ملحوظ عند :focus-visible، ومتـشيلهوش بـoutline: none.",
          "Add a clear focus style: an outline of at least 2px, or a visible colour/border change on :focus-visible, and never remove it with outline: none.",
          _none),
    Check("vis_link_purpose", "medium", "نص الرابط مش بيقول هو بيوّدي فين", "Link text does not say where it goes",
          "الرابط نصه عام («اضغط هنا»، «المزيد») أو فاضي من غير aria-label أو عنوان صورة، فالقارئ — وقارئ الشاشة — "
          "ما بيعرفش الرابط بيوّدي فين قبل ما يضغط. دي WCAG 2.4.4 (مستوى A).",
          "The link text is generic (\"click here\", \"read more\") or empty with no aria-label or image alt, so neither a reader nor a screen reader knows where it goes before opening it. "
          "This is WCAG 2.4.4 (level A).",
          "اكتب نص الرابط وصفًا للوجهة («أسعار الشحن»، «تحميل الكتالوج»)، أو أضف aria-label يوضح الوجهة.",
          "Write link text that names the destination (\"shipping prices\", \"download the catalogue\"), or add an aria-label that says where it goes.",
          _none),
    Check("vis_touch_small", "medium", "مساحة لمس أصغر من 24×24", "Touch target smaller than 24x24",
          "عنصر بيتلمس (رابط أو زر أو حقل) أصغر من 24×24 بكسل على الموبايل، فالضغط عليه بيصيب عنصرًا تاني. "
          "دي WCAG 2.5.8 (مستوى AA في 2.2)، والاستثناء للروابط اللي جوه جملة.",
          "A tappable element (link, button or field) is smaller than 24x24 CSS pixels on a phone, so taps land on the wrong thing. "
          "This is WCAG 2.5.8 (level AA in 2.2); links inside a sentence are the standard exception.",
          "كبّر مساحة اللمس لـ24×24 على الأقل (padding أو min-height)، أو زوّد المسافة بين العناصر المتجاورة.",
          "Make the touch area at least 24x24 (padding or min-height), or add spacing between neighbouring targets.",
          _none),
]

for _c in CHECKS:
    register(_c)

VISUAL_IDS = [c.check_id for c in CHECKS]
SEVERITY_OF = {c.check_id: c.severity for c in CHECKS}

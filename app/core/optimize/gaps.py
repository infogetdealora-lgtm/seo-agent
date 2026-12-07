"""Content Optimizer (item 58): every gap on one page, in one list.

The tool proposes, it never writes. Each row carries the field the changes
flow already edits (title, description, content, alt ...), the current value,
the target, and why it matters. Nothing here invents copy: the text is written
by the person who approves the change.
"""
from __future__ import annotations

TITLE_RANGE = (30, 60)
META_RANGE = (120, 160)
MIN_WORDS = 300


def schema_missing(schema_json) -> bool:
    """True when the page carries no structured data at all.

    The crawler stores ``{"items": [...], "valid": bool}``, so a plain truthiness
    check would never fire: an empty items list is what "no schema" looks like.
    """
    if not schema_json:
        return True
    if isinstance(schema_json, dict):
        if "items" in schema_json:
            return not schema_json.get("items")
        return not schema_json
    if isinstance(schema_json, (list, tuple)):
        return not schema_json
    return False


def page_gaps(*, title: str | None, meta: str | None, h1_count: int | None,
              word_count: int | None, images_without_alt: int | None,
              schema_json=None) -> list[dict]:
    """The gaps worth acting on, biggest first.

    Each row: field (what the changes flow edits), current, target, gap
    (positive = short of the target), key (locale key for the label).
    """
    rows: list[dict] = []
    title = (title or "").strip()
    meta = (meta or "").strip()
    words = word_count or 0
    h1 = h1_count or 0
    noalt = images_without_alt or 0

    if not title:
        rows.append({"key": "title_missing", "field": "title", "current": 0,
                     "target": TITLE_RANGE[0], "gap": TITLE_RANGE[0]})
    elif len(title) < TITLE_RANGE[0]:
        rows.append({"key": "title_short", "field": "title", "current": len(title),
                     "target": TITLE_RANGE[0], "gap": TITLE_RANGE[0] - len(title)})
    elif len(title) > TITLE_RANGE[1]:
        rows.append({"key": "title_long", "field": "title", "current": len(title),
                     "target": TITLE_RANGE[1], "gap": len(title) - TITLE_RANGE[1]})

    if not meta:
        rows.append({"key": "meta_missing", "field": "description", "current": 0,
                     "target": META_RANGE[0], "gap": META_RANGE[0]})
    elif len(meta) < META_RANGE[0]:
        rows.append({"key": "meta_short", "field": "description", "current": len(meta),
                     "target": META_RANGE[0], "gap": META_RANGE[0] - len(meta)})
    elif len(meta) > META_RANGE[1]:
        rows.append({"key": "meta_long", "field": "description", "current": len(meta),
                     "target": META_RANGE[1], "gap": len(meta) - META_RANGE[1]})

    if h1 == 0:
        rows.append({"key": "h1_missing", "field": "content", "current": 0,
                     "target": 1, "gap": 1})
    elif h1 > 1:
        rows.append({"key": "h1_many", "field": "content", "current": h1,
                     "target": 1, "gap": h1 - 1})

    if words < MIN_WORDS:
        rows.append({"key": "thin_content", "field": "content", "current": words,
                     "target": MIN_WORDS, "gap": MIN_WORDS - words})

    if noalt:
        rows.append({"key": "images_no_alt", "field": "alt", "current": noalt,
                     "target": 0, "gap": noalt})

    if schema_missing(schema_json):
        rows.append({"key": "schema_missing", "field": "content", "current": 0,
                     "target": 1, "gap": 1})

    rows.sort(key=lambda r: -r["gap"])
    return rows

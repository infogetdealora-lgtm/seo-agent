"""Comparing Pages (item 57): the gap between our page and the page that
outranks it for one query.

Every number here comes from the fetched HTML of the two pages: the rival's
through `crawler.fetch`, ours from the stored crawl row or the same fetch. No
estimate, no model guess - if a page could not be read, the caller says so
instead of showing a number.
"""
from __future__ import annotations

import re

from app.core.crawler.extract import extract_page

# the rows the comparison page shows, in the order a person would fix them
FIELDS = ("word_count", "keyword_hits", "h2_count", "schema_types",
          "title_len", "meta_len")


def _kw_hits(text: str, keyword: str) -> int:
    """How many times the exact query appears in the page text."""
    kw = re.sub(r"\s+", " ", (keyword or "").strip().lower())
    if not kw:
        return 0
    body = re.sub(r"\s+", " ", (text or "").lower())
    return body.count(kw)


def schema_types(schema_json) -> list[str]:
    """Every @type in the page's JSON-LD, flattened and de-duplicated."""
    found: list[str] = []

    def walk(node):
        if isinstance(node, dict):
            t = node.get("@type")
            if isinstance(t, str):
                found.append(t)
            elif isinstance(t, list):
                found.extend(x for x in t if isinstance(x, str))
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for value in node:
                walk(value)

    walk(schema_json)
    return sorted({t for t in found if t})


def analyze(html: str, url: str, keyword: str = "") -> dict:
    """The comparable shape of one page."""
    data = extract_page(html or "", url, url)
    text = data.get("text") or ""
    levels = ((data.get("extras") or {}).get("a11y") or {}).get("heading_levels") or []
    title = data.get("title") or ""
    meta = data.get("meta_description") or ""
    return {
        "url": url,
        "title": title,
        "title_len": len(title),
        "meta_description": meta,
        "meta_len": len(meta),
        "h1": data.get("h1") or "",
        "h1_count": data.get("h1_count") or 0,
        "h2_count": sum(1 for level in levels if level == 2),
        "word_count": data.get("word_count") or 0,
        "schema_types": schema_types(data.get("schema_json")),
        "keyword_hits": _kw_hits(text, keyword),
        "lang": data.get("lang") or "",
    }


def gaps(mine: dict, rival: dict) -> list[dict]:
    """One row per field: ours, theirs, and what we are short of.

    `short` is positive when the rival has more of it, which is the only
    direction the page turns into a to-do. Schema is compared by count of
    types, not by name.
    """
    rows = []
    for field in FIELDS:
        a, b = mine.get(field), rival.get(field)
        if isinstance(a, list):
            a, b = len(a), len(b or [])
        a = a or 0
        b = b or 0
        rows.append({"field": field, "mine": a, "rival": b, "short": max(0, b - a)})
    rows.sort(key=lambda r: (-r["short"], r["field"]))
    return rows

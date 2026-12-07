"""How a change row's entity id is shown to a person.

The stored id has to identify the target for the connector, so it can be a
whole URL, or "name:<file>" when the URL did not fit, or even a base64 data:
URI for an inline image. None of those belong on a screen: one 780px chip of
base64 widened the whole changes page to 809px on a 390px phone (measured on
the live app, 2026-12-07). The row keeps the exact id; the page shows a short
label and puts the full value in the title attribute.
"""
from __future__ import annotations

from urllib.parse import unquote, urlsplit

MAX_LABEL = 42

_INLINE = {"ar": "صورة مدمجة", "en": "inline image"}


def short_entity(entity_id: str, lang: str = "ar") -> str:
    """A short, honest label for an entity id. Never the raw data: URI."""
    raw = (entity_id or "").strip()
    if not raw:
        return ""
    low = raw.lower()
    if low.startswith("data:"):
        return _INLINE.get(lang, _INLINE["en"])
    if low.startswith("name:"):
        raw = raw[5:]
    elif "://" in raw:
        path = unquote(urlsplit(raw).path)
        name = path.rsplit("/", 1)[-1]
        if name:
            raw = name
    if len(raw) <= MAX_LABEL:
        return raw
    return raw[: MAX_LABEL - 1] + "…"


def entity_title(entity_id: str) -> str:
    """What the tooltip shows: the exact id, except a data: URI, which is noise."""
    raw = (entity_id or "").strip()
    if raw.lower().startswith("data:"):
        return ""
    return raw[:300]

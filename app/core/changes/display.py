"""How a change row's entity id is shown to a person.

The stored id has to identify the target for the connector, so it can be a
whole URL, or "name:<file>" when the URL did not fit, or even a base64 data:
URI for an inline image. None of those belong on a screen: one 780px chip of
base64 widened the whole changes page to 809px on a 390px phone (measured on
the live app, 2026-12-07). The row keeps the exact id; the page shows a short
label and puts the full value in the title attribute.
"""
from __future__ import annotations

import re
from urllib.parse import unquote, urlsplit

MAX_LABEL = 42

_INLINE = {"ar": "صورة مقترحة", "en": "Suggested image"}


def short_entity(entity_id: str, lang: str = "ar") -> str:
    """A short, honest label for an entity id. Never the raw data: URI."""
    raw = (entity_id or "").strip()
    if not raw:
        return ""
    if is_inline_image(raw):
        # a data: URI, or the "name:<mime>;base64,…" form the connector stores
        # when an inline image had no address
        return _INLINE.get(lang, _INLINE["en"])
    low = raw.lower()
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


def is_inline_image(entity_id: str) -> bool:
    """True for the rows whose id is an inline image rather than a URL.

    The connector stores them as "name:<mime>;base64,…" when the file had no
    address, so the id itself is hundreds of characters of base64.
    """
    low = (entity_id or "").strip().lower()
    if low.startswith("data:"):
        return True
    if low.startswith("name:"):
        rest = low[5:]
        return "base64" in rest or rest.startswith("image/") or ";base64" in rest
    return False


def chip_label(entity_id: str, entity_type: str = "", lang: str = "ar") -> str:
    """The whole chip text: «صورة مقترحة» for an inline image, else type + short id."""
    if is_inline_image(entity_id):
        return _INLINE.get(lang, _INLINE["en"])
    short = short_entity(entity_id, lang)
    return f"{entity_type} #{short}" if entity_type else short


_DATA_URI = re.compile(r"data:[^\s\"']+", re.IGNORECASE)


def value_text(value: str, lang: str = "ar") -> str:
    """A before/after value with any inline image swapped for words.

    Some stored values carry a whole data: URI before their readable text
    ("data:image/svg+xml;base64,… — اتصل بنا"), which is unbreakable and
    widened the page on a phone. The readable part is kept.
    """
    raw = (value or "").strip()
    if not raw or "base64" not in raw.lower() and "data:" not in raw.lower():
        return raw
    label = _INLINE.get(lang, _INLINE["en"])
    cleaned = _DATA_URI.sub(label, raw)
    cleaned = re.sub(r"\s*[—–-]\s*" + re.escape(label), label, cleaned)
    cleaned = re.sub(r"\s{2,}", " ", cleaned).strip()
    return cleaned or label


def entity_title(entity_id: str) -> str:
    """What the tooltip shows: the exact id, except a data: URI, which is noise."""
    raw = (entity_id or "").strip()
    if is_inline_image(raw):
        return ""
    return raw[:300]

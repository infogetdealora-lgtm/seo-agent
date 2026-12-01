"""Pixel-width approximation for title/meta length.
Title limits ~580px, meta description ~920px (desktop). Arabic glyphs are
wider than latin on average; widths below are documented approximations,
not font metrics (see docs/ASSUMPTIONS.md)."""
import unicodedata

TITLE_PX_LIMIT = 580
META_PX_LIMIT = 920


def _char_px(ch: str) -> float:
    o = ord(ch)
    if ch in "iljtfI.,:;'|! ":
        return 3.0
    if 0x0600 <= o <= 0x06FF or 0xFB50 <= o <= 0xFEFF:  # Arabic blocks
        return 8.0 if unicodedata.combining(ch) == 0 else 0.0
    if ch.isdigit():
        return 6.0
    if ch.isupper():
        return 8.0
    if o > 0x2E7F:  # CJK etc.
        return 10.0
    return 6.0  # lowercase latin default


def pixel_width(text: str) -> int:
    return int(sum(_char_px(c) for c in text or ""))

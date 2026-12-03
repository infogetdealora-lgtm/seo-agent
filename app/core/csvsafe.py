"""CSV cell hardening.

A spreadsheet opens a CSV cell that starts with = + - @ (or a tab / carriage
return) as a formula. Our CSV exports carry text we did not author - page
titles, slugs, alt suggestions, URLs - so a value could run in the client's
Excel. Prefixing the cell with an apostrophe keeps it text and leaves the
visible value unchanged (Kareem review, 2026-12-04).
"""
from __future__ import annotations

DANGEROUS_PREFIXES = ("=", "+", "-", "@", "\t", "\r")


def safe_cell(value) -> str:
    if value is None:
        return ""
    text = str(value)
    if text[:1] in DANGEROUS_PREFIXES:
        return "'" + text
    return text


def safe_row(values) -> list[str]:
    return [safe_cell(v) for v in values]

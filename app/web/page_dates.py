"""When each public page last changed, so the sitemap can say so honestly.

A lastmod that is really the build time teaches Google to ignore the field: it
moves on every deploy while the words do not change. These dates move only when
someone edits the page, and a test recomputes the hash of the page's words and
fails when they drift without the date - so the date cannot rot silently.
"""
from __future__ import annotations

import hashlib

# path -> (lastmod, sha256 of the words that make the page)
SITEMAP_PAGES: dict[str, tuple[str, str]] = {
    # The landing changed on 2026-12-10: one description in three tags, and the
    # copy the parent approved. /en is the same template, same words, other
    # language block.
    "/": ("2026-12-10", "ef55dc30f57460b91acd550eb3dfbd9a055f63c1b90b686f7215dab6a605b4ed"),
    "/en": ("2026-12-10", "ef55dc30f57460b91acd550eb3dfbd9a055f63c1b90b686f7215dab6a605b4ed"),
}

# template -> the hash recorded above, checked by tests/test_sitemap_lastmod.py
PAGE_TEMPLATES = {"/": "app/web/templates/landing.html",
                  "/en": "app/web/templates/landing.html"}


def page_hash(*parts: str) -> str:
    return hashlib.sha256("\x1f".join(parts).encode("utf-8")).hexdigest()


def lastmod(path: str) -> str:
    row = SITEMAP_PAGES.get(path)
    return row[0] if row else ""

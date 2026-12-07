"""Alt-text auto-fix (spec item ب8, full version).

The crawler records every image that has no alt (page.extras["images_missing_alt"]).
This module turns that into concrete Change rows: one per image, with a suggested
alt built from the file name and the page it sits on. Nothing is written to the
site here — the change engine does that, and only after the owner approves it.

Suggestions are deliberately plain: we describe what the file name says (after
cleaning size suffixes and separators) plus the page title, in the site's own
language. No model call, no invented facts about the picture.
"""
from __future__ import annotations

import re
from urllib.parse import unquote, urlsplit

from sqlalchemy.orm import Session

from app.core.changes import engine
from app.db.models import Page

_STOP = {"img", "image", "images", "photo", "pic", "picture", "dsc", "screenshot",
         "final", "copy", "min", "scaled", "small", "large", "thumb", "thumbnail",
         # extension words people paste into the file name, and CDN noise
         "png", "jpg", "jpeg", "webp", "avif", "gif", "svg", "bmp", "heic",
         "untitled", "default", "placeholder", "whatsapp", "telegram",
         "download", "file", "asset", "assets", "media", "uploads", "cache"}
_HEXISH = re.compile(r"^(?:[0-9a-f]{6,}|[A-Za-z0-9]{18,})$")   # hashes, base64 names
_SIZE = re.compile(r"[-_ ]?\d{2,4}(?:x\d{2,4})?$")


def alt_from_src(src: str) -> str:
    """Readable words from an image file name: no path, no size suffix, no extension."""
    # An inline image carries its bytes in the URL: there is no file name to
    # read, only base64, and nothing on the site to write an alt onto
    # (measured on the live changes page, 2026-12-07).
    if (src or "").strip().lower().startswith("data:"):
        return ""
    name = unquote(urlsplit(src or "").path.rsplit("/", 1)[-1])
    name = re.sub(r"\.[a-z0-9]{2,5}$", "", name, flags=re.I)
    name = re.sub(r"[_\-.+]+", " ", name)
    name = _SIZE.sub("", name.strip())
    words = [w for w in name.split() if w and not w.isdigit()]
    words = [w for w in words if w.lower() not in _STOP]
    # a random token (hash, camera counter, base64) says nothing about the picture
    words = [w for w in words if not _HEXISH.match(w)]
    return " ".join(words).strip()


def suggest(src: str, page_title: str, lang: str = "ar") -> str:
    """A short, honest alt: what the file name says, anchored to the page."""
    base = alt_from_src(src)
    title = (page_title or "").strip()
    if not base:
        # nothing readable in the name: say nothing rather than invent a caption
        return ""
    if title and base.lower() not in title.lower():
        joiner = " — " if lang != "ar" else " — "
        return (base[:80] + joiner + title[:60]).strip()
    return base[:120]


def propose_for_run(db: Session, project, run_id: int) -> int:
    """Create (or refresh) one proposed alt change per image without alt.

    Returns the number of changes proposed. Re-running on a newer crawl of the
    same project updates the existing proposal instead of piling up duplicates.
    """
    pages = (db.query(Page).filter(Page.crawl_run_id == run_id)
             .filter(Page.extras.isnot(None)).all())
    made = 0
    for page in pages:
        extras = page.extras or {}
        for item in (extras.get("images_missing_alt") or []):
            src = (item or {}).get("src") or ""
            if not src or src.strip().lower().startswith("data:"):
                continue
            after = suggest(src, page.title, getattr(project, "default_language", "ar"))
            if not after:
                continue
            row = engine.propose(
                db, project.id, "image", image_key(src), "alt", "", after,
                reason_ar=f"هذه الصورة في {page.url} بلا نص بديل (alt).")
            if row:
                made += 1
    return made


MAX_ENTITY_ID = 100      # changes.entity_id is String(100)


def image_key(src: str) -> str:
    """What the change row stores for an image.

    The full URL fits in the column for most images. When it does not, store
    the file name instead: the connector resolves media by name, so a long CDN
    URL is no longer cut in half and lost (Kareem review, 2026-12-04).
    """
    src = src or ""
    if len(src) <= MAX_ENTITY_ID:
        return src
    name = unquote(urlsplit(src).path.rsplit("/", 1)[-1])
    return "name:" + (name or src)[:MAX_ENTITY_ID - 5]


def still_missing(db: Session, project_id: int) -> int:
    """How many images still have no approved-and-applied alt."""
    from app.db.models import Change

    rows = (db.query(Change)
            .filter_by(project_id=project_id, entity_type="image", field="alt")
            .all())
    return sum(1 for r in rows if r.status not in ("applied", "verified"))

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


_TRACKER = re.compile(
    r"(facebook\.com/tr|google-analytics\.com|googletagmanager\.com|"
    r"doubleclick\.net|/pixel|/collect\?|analytics\.)", re.I)


def is_tracker(src: str) -> bool:
    """A measurement pixel is not content: it must never get an alt."""
    return bool(_TRACKER.search(src or ""))


def _clean(text, limit: int = 140) -> str:
    t = " ".join((text or "").split())
    if len(t) > limit:
        t = t[:limit].rsplit(" ", 1)[0].rstrip("،,.;:")
    return t


def suggest_from_item(item: dict, page_title: str, lang: str = "ar"):
    """(alt, source) for one image, from the page itself first.

    Order: the caption the page prints under the image, the image's own title
    attribute, the text of the link it sits in, then the words in its file name,
    then the nearest block of text. A picture with none of these keeps no alt:
    an invented description is worse than a missing one (د. أحمد, 8 December).
    """
    item = item or {}
    for key, source in (("caption", "caption"), ("title", "title"), ("link", "link")):
        val = _clean(item.get(key))
        if len(val) >= 3:
            return val, source
    base = alt_from_src(item.get("src") or "")
    if base:
        return suggest(item.get("src") or "", page_title, lang), "filename"
    near = _clean(item.get("near"))
    if len(near) >= 3:
        return near, "near"
    return "", "none"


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


def propose_for_run(db: Session, project, run_id: int, report: dict = None) -> int:
    """Create (or refresh) one proposed alt change per image without alt.

    Returns the number of changes proposed. Re-running on a newer crawl of the
    same project updates the existing proposal instead of piling up duplicates.
    When `report` is a dict it is filled with how many images got a suggestion,
    how many were left alone, and where each suggestion came from.
    """
    pages = (db.query(Page).filter(Page.crawl_run_id == run_id)
             .filter(Page.extras.isnot(None)).all())
    made = 0
    left = 0
    by_source: dict = {}
    for page in pages:
        extras = page.extras or {}
        for item in (extras.get("images_missing_alt") or []):
            item = item or {}
            src = item.get("src") or ""
            if not src or src.strip().lower().startswith("data:"):
                continue
            if is_tracker(src):
                left += 1
                by_source["tracker"] = by_source.get("tracker", 0) + 1
                continue
            after, source = suggest_from_item(
                item, page.title, getattr(project, "default_language", "ar"))
            if not after:
                left += 1
                by_source["none"] = by_source.get("none", 0) + 1
                continue
            by_source[source] = by_source.get(source, 0) + 1
            row = engine.propose(
                db, project.id, "image", image_key(src), "alt", "", after,
                reason_ar=f"هذه الصورة في {page.url} بلا نص بديل (alt).")
            if row:
                made += 1
    if report is not None:
        report.update({"written": made, "left": left, "by_source": by_source})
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

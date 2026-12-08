"""Alt-text auto-fix (spec item ب8, full version).

The crawler records every image that has no alt (page.extras["images_missing_alt"]).
This module turns that into concrete Change rows: one per image, with a suggested
alt taken from the page itself. Nothing is written to the site here — the change
engine does that, and only after the owner approves it.

Only four sources are allowed, and all four are page content: the caption the
page prints under the image, the image's own title attribute, the text of the
link it sits in, and the nearest block of text around it. The file name is not
one of them: a name like `AWARDS-12-EN.jpg` says nothing about the picture, and
an alt built from it plus the page title is a guess dressed up as content. An
image with none of the four keeps no alt at all (د. أحمد, 8 December).
"""
from __future__ import annotations

import re
from urllib.parse import unquote, urlsplit

from sqlalchemy.orm import Session

from app.core.changes import engine
from app.db.models import Page

_TRACKER = re.compile(
    r"(facebook\.com/tr|google-analytics\.com|googletagmanager\.com|"
    r"doubleclick\.net|/pixel|/collect\?|analytics\.)", re.I)

# Every row this module writes carries this prefix, so a later run can tell its
# own pending proposals apart from ones the owner typed by hand.
REASON_PREFIX = "هذه الصورة في "


def is_tracker(src: str) -> bool:
    """A measurement pixel is not content: it must never get an alt."""
    return bool(_TRACKER.search(src or ""))


def _clean(text, limit: int = 140) -> str:
    t = " ".join((text or "").split())
    if len(t) > limit:
        t = t[:limit].rsplit(" ", 1)[0].rstrip("،,.;:")
    return t


def suggest_from_item(item: dict):
    """(alt, source) for one image, from the page content only.

    Order: the caption the page prints under the image, the image's own title
    attribute, the text of the link it sits in, then the nearest block of text.
    A picture with none of these keeps no alt: an invented description is worse
    than a missing one (د. أحمد, 8 December).
    """
    item = item or {}
    for key, source in (("caption", "caption"), ("title", "title"), ("link", "link")):
        val = _clean(item.get(key))
        if len(val) >= 3:
            return val, source
    near = _clean(item.get("near"))
    if len(near) >= 3:
        return near, "near"
    return "", "none"


def propose_for_run(db: Session, project, run_id: int, report: dict = None) -> int:
    """Create (or refresh) one proposed alt change per image without alt.

    Returns the number of changes proposed. Re-running on a newer crawl of the
    same project updates the existing proposal instead of piling up duplicates,
    and drops this module's own pending proposals for images that no longer have
    a source on the page (the owner never sees a suggestion the page cannot back).
    When `report` is a dict it is filled with how many images got a suggestion,
    how many were left alone, where each suggestion came from, and how many stale
    proposals were removed.
    """
    pages = (db.query(Page).filter(Page.crawl_run_id == run_id)
             .filter(Page.extras.isnot(None)).all())
    made = 0
    left = 0
    by_source: dict = {}
    keep = set()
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
            after, source = suggest_from_item(item)
            if not after:
                left += 1
                by_source["none"] = by_source.get("none", 0) + 1
                continue
            key = image_key(src)
            if key in keep:          # the same image on two pages is one change
                continue
            keep.add(key)
            by_source[source] = by_source.get(source, 0) + 1
            row = engine.propose(
                db, project.id, "image", key, "alt", "", after,
                reason_ar=f"{REASON_PREFIX}{page.url} بلا نص بديل (alt).")
            if row:
                made += 1
    pruned = prune_stale(db, project.id, keep)
    if report is not None:
        report.update({"written": made, "left": left, "by_source": by_source,
                       "pruned": pruned})
    return made


def prune_stale(db: Session, project_id: int, keep: set) -> int:
    """Remove this module's pending alt proposals that no page backs any more."""
    from app.db.models import Change

    rows = (db.query(Change)
            .filter_by(project_id=project_id, entity_type="image", field="alt",
                       status="proposed")
            .all())
    gone = 0
    for row in rows:
        if row.entity_id in keep:
            continue
        if not (row.reason_ar or "").startswith(REASON_PREFIX):
            continue        # the owner wrote this one; not ours to remove
        db.delete(row)
        gone += 1
    if gone:
        db.commit()
    return gone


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

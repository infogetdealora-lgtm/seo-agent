"""The speed queue: PageSpeed runs on the worker, never inside a request.

A run is a `pagespeed_results` row: queued -> running -> done|failed. The
worker claims one queued row per turn, so a 30-120s measurement never holds a
web request and never competes with a crawl for the crawl slot (parent,
2026-12-11: the speed queue is its own queue).
"""
import datetime as dt

from app.db.models import PageSpeedResult


def enqueue(db, project_id: int, url: str, strategy: str = "mobile") -> PageSpeedResult:
    """Queue one measurement. Returns the row."""
    row = PageSpeedResult(project_id=project_id, url=(url or "")[:1000],
                          strategy="desktop" if strategy == "desktop" else "mobile",
                          status="queued")
    db.add(row)
    db.commit()
    return row


def claim(db, owner: str):
    """Take the oldest queued row, or None. One row, one worker."""
    row = (db.query(PageSpeedResult).filter_by(status="queued")
           .order_by(PageSpeedResult.id.asc()).first())
    if row is None:
        return None
    row.status = "running"
    row.claimed_by = owner
    row.claimed_at = dt.datetime.utcnow()
    db.commit()
    return row


def finish(db, row, result: dict | None, error: str = "") -> None:
    if result is not None:
        row.scores = result.get("scores")
        row.metrics = result.get("metrics")
        row.field_data = result.get("field")
        row.audits = result.get("audits")
        row.status = "done"
        row.error = None
    else:
        row.status = "failed"
        row.error = (error or "pagespeed failed")[:500]
    row.finished_at = dt.datetime.utcnow()
    db.commit()


def reap(db, older_than_s: int = 600) -> int:
    """A row left 'running' by a restart goes back to the queue."""
    cut = dt.datetime.utcnow() - dt.timedelta(seconds=older_than_s)
    rows = (db.query(PageSpeedResult)
            .filter(PageSpeedResult.status == "running",
                    PageSpeedResult.claimed_at != None,  # noqa: E711
                    PageSpeedResult.claimed_at < cut).all())
    for r in rows:
        r.status = "queued"
        r.claimed_by = ""
        r.claimed_at = None
    if rows:
        db.commit()
    return len(rows)

def queued_seconds(db) -> int | None:
    """Age of the oldest speed row still waiting for a worker, in seconds."""
    oldest = (db.query(PageSpeedResult).filter(PageSpeedResult.status == "queued")
              .order_by(PageSpeedResult.id).first())
    if oldest is None or oldest.created_at is None:
        return None
    return int((dt.datetime.utcnow() - oldest.created_at).total_seconds())


def key_payload(db) -> dict | None:
    """The PageSpeed key, decrypted, to hand to the worker inside a wake call.

    The web holds ENCRYPTION_KEY; the worker never does. The value only ever
    travels in the request body and the worker keeps it in memory.
    """
    from app.db.models import AppSetting
    try:
        from app.core.crypto import decrypt_secret
        setting = db.get(AppSetting, "pagespeed_api_key")
        if setting is None or not setting.value:
            return None
        plain = decrypt_secret(setting.value)
    except Exception:  # noqa: BLE001 - a bad key must never stop the wake
        return None
    return {"speed_key": plain} if plain else None


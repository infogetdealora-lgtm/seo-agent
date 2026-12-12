"""Incremental GSC sync into gsc_queries (Phase 2, spec item 2).

First sync pulls the last 28 days of (date, query, page) rows; later syncs
pull only dates newer than the newest stored date, minus a 3-day overlap
(GSC data is finalized with ~2-3 day lag and can be revised)."""
import datetime as dt
from sqlalchemy import func
from app.db.models import GscQuery
from .google import valid_access_token, read_creds, query_analytics

OVERLAP_DAYS = 3
FIRST_SYNC_DAYS = 28


def attempt_sync(db, project_id: int) -> dict:
    """Run one GSC sync for a project and record the outcome on its connection.

    Every attempt stamps connections.sync_attempted_at and stores either the
    row count or the error, so the connections page can show why a sync
    produced nothing instead of leaving the user with an empty dashboard.
    """
    from app.db.models import Connection, Project

    def _conn():
        return (db.query(Connection).filter_by(project_id=project_id, type="gsc")
                .order_by(Connection.id.desc()).first())

    project, conn = db.get(Project, project_id), _conn()
    if project is None or conn is None or conn.status != "active":
        return {"ok": False, "rows": 0, "error": "no active connection"}
    conn.sync_attempted_at = dt.datetime.utcnow()
    try:
        rows = sync_project(db, project, conn)
        creds = read_creds(conn.encrypted_credentials)
        err = None
        if not creds.get("property"):
            err = "no Search Console property stored on this connection"
        conn.sync_rows = rows
        conn.sync_error = err
        db.commit()
        return {"ok": err is None, "rows": rows, "error": err}
    except Exception as exc:  # noqa: BLE001 - the message is the whole point
        db.rollback()
        conn = _conn()
        if conn is not None:
            conn.sync_attempted_at = dt.datetime.utcnow()
            conn.sync_rows = 0
            conn.sync_error = f"{type(exc).__name__}: {exc}"[:500]
            db.commit()
        return {"ok": False, "rows": 0, "error": f"{type(exc).__name__}: {exc}"}


def sync_project(db, project, conn, today: dt.date | None = None) -> int:
    """Sync one project's GSC data. Returns rows upserted."""
    today = today or dt.date.today()
    token = valid_access_token(conn)
    creds = read_creds(conn.encrypted_credentials)
    site = creds.get("property")
    if not site:
        return 0

    latest = (db.query(func.max(GscQuery.date))
              .filter(GscQuery.project_id == project.id).scalar())
    if latest:
        start = latest.date() - dt.timedelta(days=OVERLAP_DAYS)
    else:
        start = today - dt.timedelta(days=FIRST_SYNC_DAYS)
    end = today - dt.timedelta(days=1)  # yesterday; today is partial
    if start > end:
        return 0

    # Keep the window on the connection: the row count alone reads like a
    # total, and a shorter window then looks like lost data.
    conn.sync_window_start = start
    conn.sync_window_end = end

    # drop overlap window rows, then re-insert (idempotent upsert)
    db.query(GscQuery).filter(GscQuery.project_id == project.id,
                              func.date(GscQuery.date) >= start.isoformat()).delete()

    inserted = 0
    start_row = 0
    while True:
        rows = query_analytics(token, site, start.isoformat(), end.isoformat(),
                               ["date", "query", "page"], start_row=start_row)
        for r in rows:
            d = dt.date.fromisoformat(r["keys"][0])
            db.add(GscQuery(
                project_id=project.id,
                date=dt.datetime(d.year, d.month, d.day),
                query=r["keys"][1], page=r["keys"][2],
                clicks=int(r.get("clicks", 0)),
                impressions=int(r.get("impressions", 0)),
                ctr=float(r.get("ctr", 0.0)),
                position=float(r.get("position", 0.0)),
            ))
            inserted += 1
        if len(rows) < 25000:
            break
        start_row += len(rows)
    db.commit()
    return inserted

"""Which Search Console connection a project has, and whether its sync is stale.

One reader, used by the connections page, the tracking page, the sync route and
the startup catch-up. Before this, the connections page took whatever row came
last out of an unordered query while the tracking page took the highest id, so
a project with two rows could show "connected" on one page and "not connected"
on the other (Ahmed, 10 Dec).
"""
import datetime as dt
import threading

from app.db.models import Connection

# 22 hours: a daily 06:00 sync heals from a missed morning before the card
# calls it late at 26 hours, and a healthy day is not synced twice.
CATCHUP_AFTER_HOURS = 22

# One catch-up per process: two workers booting together must not both sync.
CATCHUP_LOCK = threading.Lock()


def newest_gsc(db, project_id: int):
    """The newest gsc connection row for a project, or None."""
    return (db.query(Connection)
            .filter_by(project_id=project_id, type="gsc")
            .order_by(Connection.id.desc())
            .first())


def stale_project_ids(db, now=None, hours: int = CATCHUP_AFTER_HOURS) -> list:
    """Projects whose active gsc connection has not synced within `hours`."""
    now = now or dt.datetime.utcnow()
    cutoff = now - dt.timedelta(hours=hours)
    rows = (db.query(Connection)
            .filter(Connection.type == "gsc", Connection.status == "active")
            .all())
    return [c.project_id for c in rows
            if c.sync_attempted_at is None or c.sync_attempted_at < cutoff]

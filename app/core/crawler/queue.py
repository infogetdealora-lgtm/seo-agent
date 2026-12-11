"""The crawl queue: one row per scan, claimed atomically by exactly one worker.

Why this exists: the crawl and the audit used to run in a thread inside the
web process, so a heavy scan and the API shared one 512MB instance (see the
architecture note). Here the API only writes a row and returns; a separate
worker process claims rows from the database and runs the same
`run_crawl_job` the thread used to run.

Two rules the whole file is built around:
- a claim is one conditional UPDATE, so two workers can never run the same row;
- a claim is a lease with a deadline, so a worker that dies mid-scan gives the
  row back instead of pinning it "running" forever.
"""
from __future__ import annotations

import datetime as dt
import logging
import os
import threading

from sqlalchemy import and_, or_

log = logging.getLogger(__name__)

QUEUED = "queued"
CLAIMED = "claimed"
RUNNING = "running"
DONE = "done"
FAILED = "failed"
# The error value a reaped row carries when its worker never came back.
WORKER_LOST = "__worker_lost__"

DEFAULT_LEASE_S = 90
DEFAULT_MAX_ATTEMPTS = 3
# A job that hangs must not hang forever: the lease keeps being renewed while
# the thread is alive, so a stuck crawl pinned the queue for 64 hours with
# expired_leases 0 (Ahmed, 2026-12-09). One job gets a deadline of its own
# crawl budget plus room for the audit, and past it the row goes back.
JOB_TIMEOUT = "__job_timeout__"
DEFAULT_JOB_MAX_S = 5400
AUDIT_GRACE_S = 1800


def job_max_s(cap: int = 0) -> int:
    """Wall-clock ceiling for one job: its own budget plus the audit's grace.

    CRAWL_JOB_MAX_SECONDS overrides it so a shorter ceiling needs no deploy."""
    hard = int(os.environ.get("CRAWL_JOB_MAX_SECONDS", "") or DEFAULT_JOB_MAX_S)
    want = (int(cap or 0) + AUDIT_GRACE_S) if cap else hard
    return max(300, min(hard, want))


def worker_id() -> str:
    """Stable enough to tell two workers apart in the row and the log."""
    return f"{os.environ.get('RENDER_INSTANCE_ID') or 'worker'}-{os.getpid()}"


def enqueue(db, project_id: int, cap: int, resume_id: int | None = None,
            max_attempts: int = DEFAULT_MAX_ATTEMPTS):
    """Put one scan in the queue. Returns the row the worker will pick up.

    A resume reuses the old row instead of adding a second one: the frontier
    and the audit checkpoint already live there, and the run id is what the
    report and the screen point at.
    """
    from app.db.models import CrawlRun
    now = dt.datetime.utcnow()
    if resume_id:
        row = db.get(CrawlRun, resume_id)
        if row is not None:
            row.status = QUEUED
            row.error = None
            row.finished_at = None
            row.claimed_by = None
            row.claimed_at = None
            row.lease_expires_at = None
            row.queue_cap = int(cap or 0)
            row.queued_at = now
            row.last_activity_at = now
            db.commit()
            return row
    row = CrawlRun(project_id=project_id, status=QUEUED,
                   queue_cap=int(cap or 0), queued_at=now,
                   last_activity_at=now, attempts=0)
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def queued_for(db, project_id: int):
    """The project's waiting row, if it already has one.

    A second click must not queue a second scan: the thread runner refuses a
    live run, and the queue needs the same guard or two rows would crawl the
    same site one after the other for no reason.
    """
    from app.db.models import CrawlRun
    return (db.query(CrawlRun)
            .filter(CrawlRun.project_id == project_id,
                    CrawlRun.status.in_((QUEUED, CLAIMED)))
            .order_by(CrawlRun.id).first())


def claim(db, owner: str | None = None, lease_s: int = DEFAULT_LEASE_S):
    """Take the oldest queued row. None when the queue is empty.

    The claim is a conditional UPDATE on `status='queued'`: the database
    decides the winner, not the order two processes happened to read the table
    in. A row another worker grabbed between our SELECT and our UPDATE simply
    matches zero rows and we walk on.
    """
    from app.db.models import CrawlRun
    owner = owner or worker_id()
    now = dt.datetime.utcnow()
    # One live job at a time, across every process. The web instance and the
    # worker both poll this queue, and each one's in-process lock knows nothing
    # about the other: on 2026-12-10 two jobs sat in flight together on one
    # 512MB instance, one crawl at 0 of 6 pages and one audit that never
    # started. A live lease is the slot; a dead owner's lease expires and the
    # slot frees itself.
    busy = (db.query(CrawlRun)
            .filter(CrawlRun.status.in_((CLAIMED, RUNNING)),
                    CrawlRun.lease_expires_at.isnot(None),
                    CrawlRun.lease_expires_at > now)
            .first())
    if busy is not None:
        return None
    for _ in range(5):  # a lost race is normal, not an error
        # A row whose owner died is work, not furniture: take the oldest queued
        # row OR a claimed/running row whose lease has expired, and resume it.
        # Without this an orphaned row waited for the seven-minute stall sweep,
        # and a scan the worker had already started could never be picked up
        # again (project 21, run 67, 2026-12-10: claimed 17:55, owner restarted
        # 17:59, lease dead at 17:57 - and nothing could claim it).
        row = (db.query(CrawlRun)
               .filter(or_(CrawlRun.status == QUEUED,
                           and_(CrawlRun.status.in_((CLAIMED, RUNNING)),
                                or_(CrawlRun.lease_expires_at.is_(None),
                                    CrawlRun.lease_expires_at < now))))
               .order_by(CrawlRun.id).first())
        if row is None:
            return None
        took = (db.query(CrawlRun)
                .filter(CrawlRun.id == row.id,
                        or_(CrawlRun.status == QUEUED,
                            and_(CrawlRun.status.in_((CLAIMED, RUNNING)),
                                 or_(CrawlRun.lease_expires_at.is_(None),
                                     CrawlRun.lease_expires_at < now))))
                .update({"status": CLAIMED, "claimed_by": owner,
                         "claimed_at": now,
                         "lease_expires_at": now + dt.timedelta(seconds=lease_s),
                         "attempts": (row.attempts or 0) + 1,
                         "last_activity_at": now},
                        synchronize_session=False))
        db.commit()
        if took:
            db.refresh(row)
            return row
    return None


def _over_deadline(row, now, max_s: int) -> bool:
    return bool(max_s and row.claimed_at
                and (now - row.claimed_at).total_seconds() > max_s)


def _give_back(db, row, now, error: str = JOB_TIMEOUT,
               max_attempts: int = DEFAULT_MAX_ATTEMPTS) -> str:
    """Return a stuck row to the queue, or fail it at the attempt cap."""
    if (row.attempts or 0) < max_attempts:
        row.status = QUEUED
        row.claimed_by = None
        row.claimed_at = None
        row.lease_expires_at = None
        db.commit()
        return QUEUED
    row.status = FAILED
    row.error = error
    row.finished_at = now
    row.claimed_by = None
    row.lease_expires_at = None
    db.commit()
    return FAILED


def renew(db, run_id: int, owner: str, lease_s: int = DEFAULT_LEASE_S,
          max_s: int | None = None) -> bool:
    """Push the lease deadline forward while the job is alive.

    Past the job's own ceiling the lease is not renewed: the row goes back to
    the queue (or fails with JOB_TIMEOUT) and this returns False, which is the
    worker's signal to stop keeping it alive."""
    from app.db.models import CrawlRun
    now = dt.datetime.utcnow()
    if max_s:
        row = (db.query(CrawlRun)
               .filter(CrawlRun.id == run_id, CrawlRun.claimed_by == owner,
                       CrawlRun.status.in_((CLAIMED, RUNNING))).first())
        if row is None:
            return False
        if _over_deadline(row, now, max_s):
            log.warning("run %s passed its %ss deadline: giving the row back",
                        run_id, max_s)
            _give_back(db, row, now)
            return False
    n = (db.query(CrawlRun)
         .filter(CrawlRun.id == run_id,
                 CrawlRun.claimed_by == owner,
                 CrawlRun.status.in_((CLAIMED, RUNNING)))
         .update({"lease_expires_at": now + dt.timedelta(seconds=lease_s),
                  "last_activity_at": now},
                 synchronize_session=False))
    db.commit()
    return bool(n)


def release(db, run_id: int, owner: str) -> None:
    """Drop the lease at the end of a job. Status is left as the job set it."""
    from app.db.models import CrawlRun
    (db.query(CrawlRun)
     .filter(CrawlRun.id == run_id, CrawlRun.claimed_by == owner)
     .update({"claimed_by": None, "claimed_at": None, "lease_expires_at": None},
             synchronize_session=False))
    db.commit()


def reap(db, max_attempts: int = DEFAULT_MAX_ATTEMPTS) -> int:
    """Give dead workers' rows back to the queue, or fail them for good.

    A row whose lease ran out has no live owner: either the worker died or the
    whole process went away. Under the attempt cap it goes back to `queued` so
    the next worker continues it from its frontier; at the cap it becomes a
    real failure with a reason the screen can print, so a crash loop cannot
    keep a scan in the queue forever.
    """
    from app.db.models import CrawlRun
    now = dt.datetime.utcnow()
    live = (db.query(CrawlRun)
            .filter(CrawlRun.status.in_((CLAIMED, RUNNING))).all())
    expired = [r for r in live
               if (r.lease_expires_at is not None and r.lease_expires_at < now)
               or _over_deadline(r, now, job_max_s(r.queue_cap))]
    requeued = 0
    for row in expired:
        # The reason matters on screen: a lost worker and a job that ran past
        # its ceiling are two different stories for the owner.
        stuck = _over_deadline(row, now, job_max_s(row.queue_cap))
        if _give_back(db, row, now,
                      error=JOB_TIMEOUT if stuck else WORKER_LOST,
                      max_attempts=max_attempts) == QUEUED:
            requeued += 1
    if expired:
        db.commit()
    return requeued


def stats(db) -> dict:
    """The numbers /health-detail shows. One query per fact, no joins."""
    from app.db.models import CrawlRun
    now = dt.datetime.utcnow()
    day_ago = now - dt.timedelta(hours=24)
    depth = db.query(CrawlRun).filter(CrawlRun.status == QUEUED).count()
    claimed = (db.query(CrawlRun)
               .filter(CrawlRun.status.in_((CLAIMED, RUNNING))).count())
    expired = (db.query(CrawlRun)
               .filter(CrawlRun.status.in_((CLAIMED, RUNNING)),
                       CrawlRun.lease_expires_at.isnot(None),
                       CrawlRun.lease_expires_at < now).count())
    failed_24h = (db.query(CrawlRun)
                  .filter(CrawlRun.status == FAILED,
                          CrawlRun.finished_at.isnot(None),
                          CrawlRun.finished_at >= day_ago).count())
    last = (db.query(CrawlRun)
            .filter(CrawlRun.finished_at.isnot(None))
            .order_by(CrawlRun.finished_at.desc()).first())
    last_s = None
    if last is not None and last.started_at and last.finished_at:
        last_s = int((last.finished_at - last.started_at).total_seconds())
    oldest = (db.query(CrawlRun)
              .filter(CrawlRun.status.in_((CLAIMED, RUNNING)),
                      CrawlRun.claimed_at.isnot(None))
              .order_by(CrawlRun.claimed_at).first())
    oldest_s = (int((now - oldest.claimed_at).total_seconds())
                if oldest is not None and oldest.claimed_at else None)
    ceiling = job_max_s(oldest.queue_cap) if oldest is not None else job_max_s(0)
    over = bool(oldest_s is not None and oldest_s > ceiling)
    seen = (db.query(CrawlRun)
            .filter(CrawlRun.claimed_by.isnot(None))
            .order_by(CrawlRun.last_activity_at.desc()).first())
    return {"queue_depth": depth, "in_flight": claimed,
            "expired_leases": expired, "failed_24h": failed_24h,
            "last_job_seconds": last_s,
            "last_job_id": getattr(last, "id", None),
            "oldest_job_id": getattr(oldest, "id", None),
            "oldest_job_seconds": oldest_s,
            "job_max_seconds": ceiling,
            "job_over_deadline": over,
            "worker_last_seen": (seen.last_activity_at.isoformat()
                                 if seen is not None and seen.last_activity_at
                                 else None)}


def wake(worker_url: str, secret: str, timeout_s: float = 5.0,
         payload: dict | None = None) -> bool:
    """Ask the worker service to look at the queue. Never raises.

    A free web service sleeps when nothing calls it, so the enqueue has to be
    the thing that calls it. This runs off the request path: a failed wake
    leaves the row queued (the next enqueue or the poll picks it up) and the
    person who clicked never sees an error for it.
    """
    if not worker_url:
        return False
    try:
        import httpx
        headers = {"x-worker-secret": secret} if secret else {}
        with httpx.Client(timeout=timeout_s) as client:
            r = client.post(worker_url.rstrip("/") + "/wake", headers=headers,
                            json=payload or None)
        return r.status_code < 400
    except Exception as e:  # noqa: BLE001 - a wake must never break a scan
        log.info("wake failed: %s", e)
        return False


def wake_async(worker_url: str, secret: str,
               payload: dict | None = None) -> threading.Thread:
    """Fire the wake without holding the request."""
    th = threading.Thread(target=wake, args=(worker_url, secret, 5.0, payload),
                          daemon=True,
                          name="crawl-wake")
    th.start()
    return th

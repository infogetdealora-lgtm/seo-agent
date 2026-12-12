"""The crawl worker: a second, separate process that runs scans.

It is the same image as the API with a different start command:

    uvicorn app.worker:app --host 0.0.0.0 --port $PORT

The API no longer opens a thread for a scan; it writes a `queued` row
(app/core/crawler/queue.py) and pings `POST /wake` here. That ping is also what
wakes a sleeping free web service, which is why this process has an HTTP face
at all: Render spins a free service down after 15 minutes without inbound
traffic, and the enqueue is the inbound traffic.

Nothing in the crawl itself lives here: the job is `run_crawl_job`, the same
function the in-process thread calls, so the worker cannot drift from it.
"""
from __future__ import annotations

import logging
import os
import threading
import time

from fastapi import Body, FastAPI, Header, HTTPException

from app.config import get_settings
from app.core.crawler import queue as cq

# Render's log screen shows WARNING and above through logging's last-resort
# handler, and the app's own INFO lines only reach it when a handler is
# installed. app/main.py installs one for the API process; this process never
# imports main, so every INFO line from the crawl - "crawl start", "discovery
# done", "committed pages", "crawl slot busy" - was dropped and a scan stuck at
# 0 of 6 pages left no trace at all (measured 2026-12-10, run 63/64/66/67).
for _name in ("zuhoor", "app"):
    _lg = logging.getLogger(_name)
    if not _lg.handlers:
        _h = logging.StreamHandler()
        _h.setFormatter(logging.Formatter("%(levelname)s %(name)s %(message)s"))
        _lg.addHandler(_h)
    _lg.setLevel(logging.INFO)

log = logging.getLogger("zuhoor.worker")

app = FastAPI(title="Zuhoor crawl worker", docs_url=None, redoc_url=None)

# A PageSpeed key handed over by the web stays usable this long.
SPEED_KEY_TTL = 900
_STATE = {"loop": None, "owner": cq.worker_id(), "started_at": time.time(),
          "jobs": 0, "last_job": None}
_LOCK = threading.Lock()


def _secret_ok(given: str | None) -> bool:
    want = getattr(get_settings(), "worker_secret", "") or ""
    if not want:
        # No secret configured means the service is not exposed on purpose:
        # refuse rather than run a queue for anyone who finds the URL.
        return False
    return bool(given) and given == want


def _run_speed_one(owner: str) -> bool:
    """Run one queued PageSpeed measurement. True when one ran.

    Its own queue: a speed run never takes the crawl slot, and a crawl never
    waits behind a 120s Lighthouse pass (parent, 2026-12-11).
    """
    from app.db.session import SessionLocal
    from app.core import pagespeed as ps
    from app.core import pagespeed_queue as pq
    from app.core.crypto import decrypt_secret
    from app.db.models import AppSetting

    db = SessionLocal()
    try:
        pq.reap(db)
        row = pq.claim(db, owner)
        if row is None:
            return False
        rid, url, strategy = row.id, row.url, row.strategy
        setting = db.get(AppSetting, "pagespeed_api_key")
        key = ""
        if setting is not None and setting.value:
            try:
                key = decrypt_secret(setting.value)
            except Exception:  # noqa: BLE001 - a bad stored key must not stop the queue
                key = ""
    finally:
        db.close()

    if not key:
        held = _STATE.get("speed_key")
        if held and (time.time() - held[1]) < SPEED_KEY_TTL:
            key = held[0]
    log.info("worker %s claimed pagespeed %s (%s %s) key=%s",
             owner, rid, strategy, url, "yes" if key else "missing")
    result, error = None, ""
    try:
        result = ps.run_pagespeed(url, api_key=key, strategy=strategy)
    except Exception as e:  # noqa: BLE001 - reported on the row
        error = str(e)
        log.warning("pagespeed %s failed: %s", rid, error)
    db = SessionLocal()
    try:
        from app.db.models import PageSpeedResult
        row = db.get(PageSpeedResult, rid)
        if row is not None:
            pq.finish(db, row, result, error)
    finally:
        db.close()
    _STATE["jobs"] += 1
    return True


def _run_one(owner: str) -> bool:
    """Claim and run one row. True when a job ran."""
    from app.db.session import SessionLocal
    from app.core.crawler.job import run_crawl_job

    if _run_speed_one(owner):
        return True

    db = SessionLocal()
    try:
        cq.reap(db)
        row = cq.claim(db, owner=owner,
                       lease_s=int(getattr(get_settings(), "worker_lease_s", 90) or 90))
        if row is None:
            return False
        run_id, pid = row.id, row.project_id
        cap = int(row.queue_cap or 0) or 60
        log.info("worker %s claimed run %s (project %s, cap %s)", owner, run_id, pid, cap)
        print("WORKER claimed run %s project %s cap %s" % (run_id, pid, cap), flush=True)
    finally:
        db.close()

    lease_s = int(getattr(get_settings(), "worker_lease_s", 90) or 90)
    stop = threading.Event()

    def _renew():
        """Keep the lease alive while the job runs, on its own session."""
        from app.db.session import SessionLocal as _SL
        while not stop.wait(max(5, lease_s // 3)):
            s = _SL()
            try:
                if not cq.renew(s, run_id, owner, lease_s=lease_s,
                                max_s=cq.job_max_s(cap)):
                    stop.set()   # past its deadline: the row is already back
            except Exception as e:  # noqa: BLE001 - a lost renew is not fatal
                log.info("renew failed for %s: %s", run_id, e)
            finally:
                s.close()

    keeper = threading.Thread(target=_renew, daemon=True, name=f"lease-{run_id}")
    keeper.start()
    t0 = time.time()
    try:
        run_crawl_job(pid, cap, resume_id=run_id)
    except Exception as e:  # noqa: BLE001 - the loop must survive a bad job
        log.exception("run %s raised", run_id)
        from app.core.debuglog import record_error
        record_error(e, where="crawl worker", path=f"/projects/{pid}", method="BG",
                     extra=f"run_id={run_id}")
    finally:
        stop.set()
        s = SessionLocal()
        try:
            cq.release(s, run_id, owner)
        finally:
            s.close()
        _STATE["jobs"] += 1
        _STATE["last_job"] = {"run_id": run_id, "seconds": round(time.time() - t0, 1)}
        log.info("run %s finished in %.1fs", run_id, time.time() - t0)
    return True


def _loop(owner: str) -> None:
    """Poll, claim, run; end the loop after a quiet spell so the service sleeps."""
    poll = max(1, int(getattr(get_settings(), "worker_poll_s", 5) or 5))
    idle_exit = max(poll, int(getattr(get_settings(), "worker_idle_exit_s", 120) or 120))
    idle = 0
    log.info("worker %s loop start (poll %ss, idle exit %ss)", owner, poll, idle_exit)
    while idle < idle_exit:
        try:
            # A row left 'running' by a restart is not work and not a slot:
            # close it here, because the web no longer runs ticks when the
            # worker is the runner, and an orphaned 'running' row blocks the
            # project's next scan on the one-running-run index (project 21,
            # 2026-12-10).
            try:
                from app.db.session import SessionLocal as _SL
                from app.core.crawler.tick import close_stalled as _cs
                _s2 = _SL()
                try:
                    _cs(_s2)
                finally:
                    _s2.close()
            except Exception:  # noqa: BLE001 - the sweep must never stop the loop
                pass
            ran = _run_one(owner)
        except Exception as e:  # noqa: BLE001 - never let the loop die
            log.exception("worker loop error")
            ran = False
        if ran:
            idle = 0
        else:
            idle += poll
            time.sleep(poll)
    log.info("worker %s idle %ss: loop ends, service may sleep", owner, idle)
    with _LOCK:
        _STATE["loop"] = None


def start_loop() -> bool:
    """Start the loop unless it is already running. True when it started one."""
    with _LOCK:
        th = _STATE.get("loop")
        if th is not None and th.is_alive():
            return False
        th = threading.Thread(target=_loop, args=(_STATE["owner"],), daemon=True,
                              name="crawl-worker")
        _STATE["loop"] = th
        th.start()
        return True


@app.post("/wake")
def wake(x_worker_secret: str | None = Header(default=None, alias="x-worker-secret"),
         body: dict | None = Body(default=None)):
    """Start the loop. Called by the API right after a row is queued.

    The web decrypts the PageSpeed key (it holds ENCRYPTION_KEY) and hands it
    over here, so this service never needs that key. It stays in memory only,
    for SPEED_KEY_TTL seconds, and is never logged.
    """
    if not _secret_ok(x_worker_secret):
        raise HTTPException(status_code=403, detail="forbidden")
    if isinstance(body, dict) and body.get("speed_key"):
        _STATE["speed_key"] = (str(body["speed_key"]), time.time())
    started = start_loop()
    return {"ok": True, "started": started, "worker": _STATE["owner"]}


@app.get("/health")
def health():
    """Is the loop alive, and is there anything to do."""
    from app.db.session import SessionLocal
    db = SessionLocal()
    try:
        st = cq.stats(db)
    except Exception:  # noqa: BLE001 - health must answer even on a bad DB
        st = {}
    finally:
        db.close()
    th = _STATE.get("loop")
    return {"ok": True, "worker": _STATE["owner"],
            "loop_running": bool(th and th.is_alive()),
            "jobs_run": _STATE["jobs"], "last_job": _STATE["last_job"],
            "uptime_s": int(time.time() - _STATE["started_at"]), "queue": st}


@app.on_event("startup")
def _on_startup():
    """A worker that restarts with work waiting must not sit idle."""
    from app.db.session import SessionLocal
    db = SessionLocal()
    try:
        st = cq.stats(db)
        pending = st.get("queue_depth", 0)
        # A row whose lease expired is work too: with queue_depth 0 and a stuck
        # in_flight row the loop never started, so nothing ever reaped it and
        # the project stayed «الفحص جارٍ…» for hours (measured 2026-12-12).
        pending += st.get("expired_leases", 0)
    except Exception:  # noqa: BLE001
        pending = 0
    finally:
        db.close()
    if pending:
        start_loop()
    log.info("worker %s up (queue depth %s)", _STATE["owner"], pending)


if __name__ == "__main__":  # `python -m app.worker` for a local run
    import uvicorn
    uvicorn.run("app.worker:app", host="0.0.0.0",
                port=int(os.environ.get("PORT") or 8001))

"""Prove the worker queue locally: statuses, progress, a killed worker, and no
double execution. Nothing here touches the live service.

Run it in the workspace box:

    python scripts/verify_worker_queue.py

It starts a tiny local site, points the app at a throwaway sqlite file, queues
one scan, runs the worker loop in real subprocesses and prints one line per
claim it proved. A non-zero exit means a claim did not hold.
"""
from __future__ import annotations

import http.server
import json
import os
import socketserver
import subprocess
import sys
import tempfile
import threading
import time

PAGES = [f"/p{i}" for i in range(8)]
SERVED: dict[str, int] = {}
LOCK = threading.Lock()


class Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802 - stdlib naming
        path = self.path.split("?")[0]
        if path == "/robots.txt":
            body = b"User-agent: *\nAllow: /\n"
            self.send_response(200)
            self.send_header("Content-Type", "text/plain")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if path in ("/sitemap.xml", "/sitemap_index.xml"):
            self.send_response(404)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        if path == "/__count":
            body = json.dumps({"served": SERVED, "total": sum(SERVED.values())}).encode()
        else:
            with LOCK:
                SERVED[path] = SERVED.get(path, 0) + 1
            links = "".join(f'<a href="{p}">{p}</a>' for p in PAGES)
            body = (f"<html><head><title>t {path}</title></head><body>"
                    f"<h1>fixture {path}</h1><p>{'word ' * 120}</p>{links}"
                    f"</body></html>").encode()
            time.sleep(0.3)   # slow enough to kill the worker mid-scan
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):
        pass


class Server(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True


WORKER = """
import sys, time, logging
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
# The fixture site is on 127.0.0.1, which the SSRF guard blocks on purpose.
# This patch lives only in this verification script's worker process.
import app.core.netguard as ng
ng.safe_url = lambda url: True
# The audit is untouched by the queue and takes minutes on a real project; this
# run proves the queue, so the audit is stubbed here and only here.
import app.core.audit.runner as _ar
_ar.run_audit = lambda *a, **k: 0
from app.worker import start_loop, _STATE
start_loop()
th = _STATE.get("loop")
deadline = time.time() + 180
while th is not None and th.is_alive() and time.time() < deadline:
    time.sleep(0.2)
"""


def main() -> int:
    sys.path.insert(0, os.getcwd())
    tmp = tempfile.mkdtemp(prefix="zuhoor-queue-")
    db_path = os.path.join(tmp, "queue.db")
    os.environ["DATABASE_URL"] = f"sqlite:///{db_path}"
    os.environ["WORKER_SECRET"] = "local-secret"
    os.environ["WORKER_POLL_S"] = "1"
    os.environ["WORKER_IDLE_EXIT_S"] = "5"
    os.environ["WORKER_LEASE_S"] = "20"
    os.environ["CRAWL_RUNNER"] = "worker"
    os.environ["CRAWL_RATE_LIMIT_RPS"] = "20"
    os.environ["CRAWL_WORKERS"] = "2"
    # The project's declared pace wins over everything (that rule is Dr Ahmed's
    # and it is right for a real site). The fixture is local, so give it a
    # small budget: 13 pages / 10s instead of the 3600s default, which would
    # space requests 46 seconds apart and look like a hang.
    os.environ["CRAWL_TIME_BUDGET_S"] = "4"
    # Keep the audit cheap: this run is about the queue, not about link probes
    # or a browser pass (the fixture has neither).
    os.environ["LINK_PROBE_MAX_MANUAL"] = "1"
    os.environ["LINK_PROBE_MAX_SECONDS_MANUAL"] = "3"
    os.environ["LINK_PROBE_INTERVAL"] = "0.05"
    os.environ["AUDIT_BUDGET_S_MANUAL"] = "20"
    os.environ["VISUAL_AUDIT"] = "false"

    srv = Server(("127.0.0.1", 0), Handler)
    port = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{port}"

    from app.db.models import Base, CrawlRun, Project
    from app.db.session import SessionLocal, engine
    from app.core.crawler import queue as cq

    Base.metadata.create_all(engine)
    db = SessionLocal()
    db.add(Project(id=23, user_id=1, name="fixture", base_url=base))
    db.commit()
    # The project's own limits decide the pace (that rule is deliberate). The
    # fixture is local, so it declares a small budget: 13 pages / 10s. With the
    # 3600s default the throttle would space requests minutes apart and look
    # exactly like a hang.
    from app.core import projsettings
    projsettings.set_value(db, 23, "max_pages", str(len(PAGES) + 1))
    projsettings.set_value(db, 23, "time_budget_s", "4")
    db.commit()

    def run_worker(tag: str, kill_after: float | None = None):
        log = open(os.path.join(tmp, f"worker-{tag}.log"), "w")
        proc = subprocess.Popen([sys.executable, "-u", "-c", WORKER],
                                cwd=os.getcwd(),
                                env={**os.environ, "WORKER_TAG": tag},
                                stdout=log, stderr=subprocess.STDOUT)
        if kill_after is not None:
            time.sleep(kill_after)
            proc.kill()
            proc.wait()
            return proc
        proc.communicate(timeout=240)
        log.close()
        return proc, open(os.path.join(tmp, f"worker-{tag}.log")).read()

    fails = []

    def check(label, ok, detail=""):
        print(("PASS  " if ok else "FAIL  ") + label + (f"  [{detail}]" if detail else ""),
              flush=True)
        if not ok:
            fails.append(label)

    # ---- 1. the API writes a queued row, the worker turns it into done
    row = cq.enqueue(db, 23, len(PAGES) + 1)
    check("queued row written", row.status == cq.QUEUED, f"id={row.id}")
    run_worker("w1")
    db.expire_all()
    row = db.get(CrawlRun, row.id)
    check("status reached done", row.status == cq.DONE, row.status)
    check("pages crawled", (row.pages_count or 0) >= len(PAGES), f"{row.pages_count} pages")
    check("claimed_by cleared at the end", not row.claimed_by, str(row.claimed_by))
    blob = json.loads(row.live_checks or "{}")
    check("progress persisted on the row", bool(blob.get("checks")),
          f"{len(blob.get('checks') or [])} checks, stage={blob.get('stage')}")
    check("no page was served twice in the first pass",
          max(SERVED.values()) == 1, f"max={max(SERVED.values())}, "
          f"pages served={sum(1 for p in PAGES if SERVED.get(p))}")

    # ---- 2. kill the worker mid-scan: the row comes back and continues
    for k in list(SERVED):
        SERVED.pop(k)
    row2 = cq.enqueue(db, 23, len(PAGES) + 1)
    # Long enough that robots.txt, the sitemap probe and at least one page are
    # stored: the project's pace (a plan budget of ~120s over 9 pages) spaces
    # requests ~13s apart, so a kill at 2s proves nothing about resuming.
    proc = run_worker("w2", kill_after=45.0)
    db.expire_all()
    row2 = db.get(CrawlRun, row2.id)
    killed_pages = row2.pages_count or 0
    check("a killed worker leaves the row in flight, not done",
          row2.status in (cq.CLAIMED, "running"), f"{row2.status}, {killed_pages} pages")
    check("some pages were already stored", killed_pages > 0, f"{killed_pages} pages")
    # the lease is what the reaper watches; a real 20s wait is pointless here
    row2.lease_expires_at = __import__("datetime").datetime.utcnow() - __import__("datetime").timedelta(seconds=1)
    db.commit()
    requeued = cq.reap(db)
    db.expire_all()
    row2 = db.get(CrawlRun, row2.id)
    check("reaper put it back in the queue", requeued == 1 and row2.status == cq.QUEUED,
          f"{row2.status}, attempts={row2.attempts}")
    run_worker("w3")
    db.expire_all()
    row2 = db.get(CrawlRun, row2.id)
    check("the resumed run finished", row2.status == cq.DONE, row2.status)
    # A resumed crawl re-fetches at most the one page that was in flight when
    # the worker died: its HTML never reached the database, so the run cannot
    # know it was read. That is at-least-once per page, and it is a different
    # claim from "the task ran twice" - the task ran once.
    dup = sorted(p for p in PAGES if SERVED.get(p, 0) > 1)
    check("the resumed scan refetched at most the page that was in flight",
          len(dup) <= 1, f"{len(dup)} page(s) fetched twice: {dup}")

    # ---- 3. two workers, one row: exactly one run
    for k in list(SERVED):
        SERVED.pop(k)
    row3 = cq.enqueue(db, 23, len(PAGES) + 1)
    a = subprocess.Popen([sys.executable, "-c", WORKER], cwd=os.getcwd(),
                         env={**os.environ, "WORKER_TAG": "a"},
                         stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    b = subprocess.Popen([sys.executable, "-c", WORKER], cwd=os.getcwd(),
                         env={**os.environ, "WORKER_TAG": "b"},
                         stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    a.communicate(timeout=240)
    b.communicate(timeout=240)
    db.expire_all()
    row3 = db.get(CrawlRun, row3.id)
    check("one row, one execution", row3.status == cq.DONE, row3.status)
    check("the site was crawled once, not twice",
          max(SERVED.values() or [0]) == 1,
          f"max={max(SERVED.values() or [0])}")

    # ---- 4. health numbers
    st = cq.stats(db)
    print("stats:", json.dumps(st, default=str))
    check("queue is empty at the end", st["queue_depth"] == 0, str(st["queue_depth"]))
    check("nothing left in flight", st["in_flight"] == 0, str(st["in_flight"]))

    db.close()
    srv.shutdown()
    print("\nRESULT:", "ALL CLAIMS HELD" if not fails else f"{len(fails)} FAILED: {fails}")
    return 0 if not fails else 1


if __name__ == "__main__":
    sys.exit(main())

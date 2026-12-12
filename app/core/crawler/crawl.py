"""Crawl orchestrator: robots.txt -> sitemaps + internal links -> pages.
Respects robots.txt, configurable max pages and rate limit."""
import datetime as dt
import logging
import threading

import httpx
from sqlalchemy.orm import Session

from app.core.heartbeat import run_heartbeat, progress as hb_progress

log = logging.getLogger(__name__)
from app.db.models import CrawlRun, Page, Issue
from .robots import parse_robots, robots_policy, sitemaps_from_robots, robots_url
from .sitemap import count_image_entries, parse_sitemap
from .fetch import (fetch, looks_empty, raw_word_count, render_with_playwright,
                    visible_text, USER_AGENT)
from .extract import extract_page, same_host, normalize_url, is_excluded_path


class CrawlBusy(RuntimeError):
    """Another crawl holds the process slot; this one never started."""


def _with_render_signal(extras, raw_words, rendered_words, js_rendered):
    """Attach the raw-vs-rendered measurement the R49 check reads."""
    out = dict(extras or {})
    if raw_words is None:
        return out
    out["render"] = {"raw_words": int(raw_words or 0),
                     "rendered_words": int(rendered_words or 0),
                     "rendered": bool(js_rendered)}
    return out


def live_run(db: Session, project_id: int, stale_minutes: int = 2):
    """The scan that is actually alive for this project, or None.

    The heartbeat decides, not the status: a deploy leaves the row 'running'
    with a dead thread behind it, and a scan must not be refused forever
    because of a row nobody is working on (2026-12-05)."""
    from sqlalchemy import func
    cutoff = dt.datetime.utcnow() - dt.timedelta(minutes=max(1, int(stale_minutes)))
    return (db.query(CrawlRun)
            .filter(CrawlRun.project_id == project_id,
                    CrawlRun.status == "running",
                    func.coalesce(CrawlRun.last_activity_at,
                                  CrawlRun.started_at) >= cutoff)
            .order_by(CrawlRun.id.desc()).first())


def close_dead_runs(db: Session, project_id: int, stale_minutes: int = 2) -> int:
    """Mark the project's running rows whose heartbeat stopped as interrupted,
    so the one-live-scan index can take a new row."""
    from sqlalchemy import func
    cutoff = dt.datetime.utcnow() - dt.timedelta(minutes=max(1, int(stale_minutes)))
    rows = (db.query(CrawlRun)
            .filter(CrawlRun.project_id == project_id,
                    CrawlRun.status == "running",
                    func.coalesce(CrawlRun.last_activity_at,
                                  CrawlRun.started_at) < cutoff)
            .all())
    from app.core.heartbeat import is_live
    n = 0
    for r in rows:
        if is_live(r.id):
            log.warning("close_dead_runs: run %s is silent but its thread is alive; left running", r.id)
            continue
        log.warning("close_dead_runs: run %s -> failed/__interrupted__ (project %s)", r.id, project_id)
        r.status = "failed"
        r.error = "__interrupted__"
        r.finished_at = dt.datetime.utcnow()
        n += 1
    if n:
        db.commit()
    return n


_GATE_LOCK = threading.Lock()
_GATE = {"n": None, "sem": None}


def _crawl_gate() -> threading.BoundedSemaphore:
    """One crawl at a time (configurable), so a second scan waits instead of
    doubling the memory the instance is already short of."""
    from app.config import get_settings
    n = max(1, int(getattr(get_settings(), "crawl_max_concurrent", 1) or 1))
    with _GATE_LOCK:
        if _GATE["sem"] is None or _GATE["n"] != n:
            _GATE["n"], _GATE["sem"] = n, threading.BoundedSemaphore(n)
        return _GATE["sem"]


def _clip(s, n=1000):
    """Fit a URL into its VARCHAR(n) column: real-world redirect targets
    (OAuth flows like /auth/google landing on accounts.google.com with
    1500+ chars of state) overflow Page.url/final_url/canonical (1000) and
    their INSERT aborts the whole batch — poisoning the session and losing
    every page in it. A clipped URL keeps the row; the tail was mostly
    one-time tokens anyway."""
    if s and len(s) > n:
        return s[:n]
    return s


def _record_fetch_issue(db, run_id, url, result):
    status = result["status"]
    if result["error"]:
        db.add(Issue(crawl_run_id=run_id, check_id="fetch_error", severity="high",
                     details={"url": url, "error": result["error"]}))
    elif status == 429:
        # Persistent rate-limit after backoff+retries: not a broken link.
        db.add(Issue(crawl_run_id=run_id, check_id="rate_limited", severity="medium",
                     details={"url": url, "status": status}))
    elif status and status >= 500:
        db.add(Issue(crawl_run_id=run_id, check_id="broken_link", severity="critical",
                     details={"url": url, "status": status}))
    elif status and status >= 400:
        db.add(Issue(crawl_run_id=run_id, check_id="broken_link", severity="high",
                     details={"url": url, "status": status}))
    chain = result["redirect_chain"]
    if len(chain) > 2:
        db.add(Issue(crawl_run_id=run_id, check_id="redirect_chain", severity="medium",
                     details={"url": url, "hops": len(chain), "chain": chain}))
    elif len(chain) == 2 and chain[-1]["status"] in (301, 302, 307, 308):
        db.add(Issue(crawl_run_id=run_id, check_id="redirect", severity="info",
                     details={"url": url, "chain": chain}))


def _set_pages_count(db: Session, run: CrawlRun) -> None:
    """Flush pending Page rows before counting: SessionLocal runs with
    autoflush=False, so a bare count() misses uncommitted pages (a 25-page
    crawl whose batches never land on the %10 commit ended up with
    pages_count=0 while 25 Page rows existed)."""
    db.flush()
    run.pages_count = db.query(Page).filter_by(crawl_run_id=run.id).count()


# Keep only the newest completed runs per project: full crawls on real sites
# store tens of thousands of issue rows each, and unbounded history blew past
# the free Postgres quota once already.
KEEP_COMPLETED_RUNS = 5


def _prune_old_runs(db: Session, project_id: int, keep: int = KEEP_COMPLETED_RUNS) -> int:
    """Delete pages/issues of completed runs beyond the newest `keep`.
    Returns the number of runs deleted."""
    runs = (db.query(CrawlRun)
            .filter(CrawlRun.project_id == project_id, CrawlRun.status == "done")
            .order_by(CrawlRun.id.desc()).all())
    stale = runs[keep:]
    for r in stale:
        db.query(Issue).filter(Issue.crawl_run_id == r.id).delete(synchronize_session=False)
        db.query(Page).filter(Page.crawl_run_id == r.id).delete(synchronize_session=False)
        db.delete(r)
    if stale:
        db.commit()
    return len(stale)


def sitemap_read(sm_list, results, base):
    """Turn the fetched sitemap bodies into what the crawl needs from them.

    Returns (page urls on this host, child sitemaps to fetch, whether any
    sitemap parsed to at least one URL, the sitemap_problem rows). A declared
    sitemap that does not answer 200 is a finding, not a shrug: the site tells
    search engines where its pages are and then does not serve the file
    (R13, R62, R272).
    """
    urls: set[str] = set()
    children: list[str] = []
    issues: list[dict] = []
    seen = False
    for sm in sm_list:
        r = results.get(sm) or {}
        if r.get("status") != 200:
            issues.append({"check_id": "sitemap_problem", "severity": "medium",
                           "details": {"sitemap": sm, "status": r.get("status")}})
            continue
        pages, ch = parse_sitemap(r.get("html") or "")
        children.extend(ch[:20])
        for u in pages:
            if same_host(u, base) and not is_excluded_path(u):
                urls.add(normalize_url(u))
        seen = seen or bool(pages)
    return urls, children, seen, issues


def sitemap_missing_issue(seen_any: bool, sm_list) -> dict | None:
    """sitemap_missing (R13, R95) when nothing declared or served parsed."""
    if seen_any:
        return None
    return {"check_id": "sitemap_missing", "severity": "medium",
            "details": {"tried": list(sm_list)}}


def _finalize_run(db: Session, run: CrawlRun, status: str,
                  error: str | None = None) -> bool:
    """Write the terminal state of a crawl run — only over 'running'
    (Kareem note 4): if the watchdog (or a human) already closed the row,
    its verdict stands and a late-finishing thread must not write 'done'
    over 'failed'. The outcome arrives as a plain value (never a pending
    attribute on run, which autoflush would push before the conditional
    UPDATE and defeat it). Returns True when this thread's verdict landed;
    on False the run object is refreshed with the real verdict.

    Entry rollback is deliberate: on a failed crawl the session may hold an
    aborted flush (PendingRollbackError), and without clearing it even the
    verdict UPDATE dies — the thread then escapes with the run pinned
    'running' until the watchdog. A poisoned-session retry uses a fresh
    session so the verdict lands even when the crawl session is unfit."""
    db.rollback()  # discard any uncommitted partial batch; committed rows stay
    target = {"finished_at": dt.datetime.utcnow(),
              "last_activity_at": dt.datetime.utcnow(),
              "pages_count": db.query(Page).filter_by(crawl_run_id=run.id).count(),
              "status": status}
    if error is not None:
        target["error"] = error

    def _flip(session) -> int:
        with session.no_autoflush:
            n = (session.query(CrawlRun)
                 .filter(CrawlRun.id == run.id, CrawlRun.status == "running")
                 .update(target, synchronize_session=False))
        session.commit()
        return n

    try:
        n = _flip(db)
    except Exception:
        db.rollback()
        from app.db.session import SessionLocal
        fresh = SessionLocal()
        try:
            n = _flip(fresh)
        finally:
            fresh.close()
    if status == "failed":
        # the silent failure فتحي chased: the verdict lands in the row and in
        # no log at all, so a failed run left no trace anywhere
        log.warning("run %s -> failed: %s", run.id, (error or "")[:300])
    db.refresh(run)
    return bool(n)


def run_crawl(db: Session, project, max_pages: int = 500, rps: float = 2.0,
              use_js: bool = True, time_budget_s: int = 480,
              resume_run: CrawlRun | None = None, finalize: bool = True,
              workers: int | None = None,
              pace_budget_s: int | None = None,
              pace_pages: int | None = None) -> CrawlRun:
    """The crawl slot, then the crawl.

    Render Free has one instance and 512MB: six workers plus the audit phase
    took the whole app down with a 502 while a scan was running (2026-12-05).
    So one crawl runs at a time, with the worker count from the config, and a
    second scan waits for the slot instead of fighting it for memory.
    """
    from app.config import get_settings
    s = get_settings()
    if workers is None:
        workers = max(1, int(getattr(s, "crawl_workers", 2) or 2))
    sem = _crawl_gate()
    wait = getattr(s, "crawl_gate_wait_s", 60)
    wait = 60.0 if wait is None else float(wait)
    if not sem.acquire(timeout=wait):
        raise CrawlBusy("another crawl is running")
    try:
        return _run_crawl_inner(db, project, max_pages=max_pages, rps=rps,
                                use_js=use_js, time_budget_s=time_budget_s,
                                resume_run=resume_run, finalize=finalize,
                                workers=workers, pace_budget_s=pace_budget_s,
                                pace_pages=pace_pages)
    finally:
        sem.release()


def apply_pace(max_pages: int, time_budget_s: int, rps: float,
               workers: int) -> tuple[float, int]:
    """The project's own limits are a promise to the site, not a suggestion.

    Project 20 runs 40 pages / 600 s — one request every 15 s — and Dr Ahmed's
    instruction (parent, 2026-12-08) is that the crawler never outruns the
    project's declared pace and that the pace is not raised: couponatkom's WAF
    blocks anything that looks like a non-browser burst and answers 403, which
    would kill the crawl itself. At a pace that slow there is nothing to
    parallelise, so the crawl runs on one worker.
    """
    if max_pages and time_budget_s:
        pace = float(max_pages) / float(time_budget_s)
        if pace > 0 and pace < rps:
            rps = pace
    if rps > 0 and (1.0 / rps) >= 5.0:
        workers = 1
    return rps, workers


def refused_by_site(result: dict) -> bool:
    """403/429 from the site itself: stop the whole crawl, do not walk on.

    A 403 or 429 is the site saying "not you, not now". Continuing pages the
    run with more of the same and risks a real block, so the crawl stops and
    the run carries one clear issue instead (parent, 2026-12-08).
    """
    return (not result.get("error")) and result.get("status") in (403, 429)


def _run_crawl_inner(db: Session, project, max_pages: int = 500, rps: float = 2.0,
                     use_js: bool = True, time_budget_s: int = 480,
                     resume_run: CrawlRun | None = None, finalize: bool = True,
                     workers: int = 2, pace_budget_s: int | None = None,
                     pace_pages: int | None = None) -> CrawlRun:
    """Concurrent crawl (threads share one httpx.Client; a global locked
    throttle keeps total request rate at rps). With resume_run, continues a
    failed/partial run: pages already stored are kept and skipped."""
    if pace_budget_s is None:
        from app.core.crawler.cap import declared_budget
        pace_budget_s = declared_budget(db, project)
    # The pace is a promise only when the project itself declared the budget.
    # A budget this code sized for a small project (6 pages -> 120 s) is not a
    # promise to anyone, and deriving the pace from it throttled the crawl to
    # one request every 20 s: robots + 20 sitemaps ate the whole budget before
    # page one and project 21 ended 0 of 6 pages twice on 2026-12-10.
    # The pace is the project's promise for the whole scan, so it comes from
    # the real page cap, never from the size of one chunk: chunking a 40-page
    # scan into tens made the pace 10/900s — one request every 90 s — and the
    # first chunk alone burned the budget (run 78, 2026-12-12: 10 of 40 pages).
    rps, workers = apply_pace(pace_pages or max_pages, pace_budget_s or 0,
                              rps, workers)
    if resume_run is not None:
        run = resume_run
        run.status = "running"
        run.error = None
        run.finished_at = None
        # A resumed row carries the heartbeat of its last run, hours old. The
        # watchdog (every minute, 2 min of silence) failed it while the thread
        # was still loading the stored pages, and the crawl went on behind a
        # "failed" row (Fathi, item 70: failed at 828 after 47s).
        run.last_activity_at = dt.datetime.utcnow()
        db.commit()
    else:
        # A new scan must not forget the checks the last one had no time for:
        # the audit starts at the first skipped check and the rest follow, so
        # the partial picture does not repeat scan after scan (Ahmed, 2026-12-05).
        close_dead_runs(db, project.id)
        run = CrawlRun(project_id=project.id, status="running")
        try:
            prev = (db.query(CrawlRun)
                    .filter(CrawlRun.project_id == project.id,
                            CrawlRun.audit_resume_from.isnot(None))
                    .order_by(CrawlRun.id.desc()).first())
            if prev is not None:
                run.audit_resume_from = prev.audit_resume_from
        except Exception:  # noqa: BLE001 - never block a crawl over this
            pass
        db.add(run)
        try:
            db.commit()
        except Exception as e:  # noqa: BLE001 - the one-live-scan index
            db.rollback()
            if "uq_crawl_runs_one_running" in str(e) or "UNIQUE" in str(e).upper():
                raise CrawlBusy("a scan is already running for this project") from e
            raise
    t0 = dt.datetime.utcnow()
    from app.core import progress as _pg
    # The checklist is the same state the status endpoint serves: one row per
    # registered check, all pending until the audit reaches them.
    try:
        from app.core.audit.base import REGISTRY as _REG
        from app.core.audit import checks as _checks  # noqa: F401  (registers)
        _pg.init_run(run.id, [(cid, c.title_ar, c.title_en) for cid, c in _REG.items()])
    except Exception:  # noqa: BLE001 - progress must never break a crawl
        pass
    # A resume picks the checklist up where the interrupted attempt left it, and
    # the page counter with it: rebuilding both from zero is what made the screen
    # read «68 مستنيين · صفحة 0/0» over a run that had done 35 checks on 1000
    # pages (Fathi, item 78, 2026-12-06).
    _saved = _pg.saved_from(run)
    if _saved:
        _pg.restore(run.id, _saved)
    # The counter on screen is "pages done of the scan's cap", so the
    # denominator is the real cap, never this job's chunk (run 79 showed
    # «10 من 10» while the scan was a 40-page one).
    _scan_cap = int(pace_pages or max_pages)
    _pg.crawl(run.id, int((_saved or {}).get("page_done") or 0), _scan_cap)
    base = project.base_url.rstrip("/")
    seen: set[str] = set()
    queue: list[str] = []
    if resume_run is not None:
        prev = db.query(Page).filter_by(crawl_run_id=run.id).all()
        seen = {p.url for p in prev if p.url}
        # the queue as it stood when the run stopped: without it a resume
        # rediscovered the site from the home page and every page it had
        # already queued was fetched again (2026-12-05)
        for u in (resume_run.frontier or []):
            if u == "__audit_phase__":  # marker, not a URL (job.AUDIT_MARK)
                continue
            nu = normalize_url(u)
            if nu and nu not in seen and nu not in queue:
                queue.append(nu)
        for p in prev:
            for link in (p.internal_links or []):
                nl = normalize_url(link)
                if nl not in seen and nl not in queue:
                    queue.append(nl)
    if not queue:
        queue = [base + "/"]
    sitemap_urls: set[str] = set()
    robots_text = ""

    outcome, outcome_err = "running", None
    log.info("run %s: crawl start project=%s cap=%s budget=%ss rps=%.4f workers=%s "
             "queue=%s", run.id, project.id, max_pages, time_budget_s, rps, workers,
             len(queue))
    _hb = run_heartbeat(run.id)
    _hb.__enter__()  # 15s liveness beat for the whole crawl phase
    try:
        with httpx.Client(timeout=12) as client:
            # robots.txt
            r = fetch(client, robots_url(base), rps)
            rp, robots_kind = robots_policy(r["status"], r["html"], base)
            if robots_kind == "available":
                robots_text = r["html"]
                # kept for the audit (R85): only this file says whether the
                # site blocks its own CSS/JS, and the check cannot fetch.
                run.robots_text = robots_text[:20000]
            elif robots_kind == "unavailable":
                db.add(Issue(crawl_run_id=run.id, check_id="robots_missing",
                             severity="low", details={"status": r["status"]}))
            else:
                # RFC 9309: we could not read the file, so we must not guess.
                # Recorded as "cannot tell", not as "missing", and the crawl
                # stops at the site root instead of ignoring the unknown rules.
                db.add(Issue(crawl_run_id=run.id, check_id="robots_unreachable",
                             severity="medium",
                             details={"status": r["status"],
                                      "error": r.get("error"),
                                      "rfc": "9309-2.3.1.4"}))
            log.info("run %s: robots done status=%s elapsed=%.1fs",
                     run.id, r.get("status"),
                     (dt.datetime.utcnow() - t0).total_seconds())
            # sitemaps (parallel: index files first, then child sitemaps)
            from concurrent.futures import ThreadPoolExecutor
            sm_list = sitemaps_from_robots(robots_text, base)
            # Discovery is bounded: robots + sitemaps run before page one, so
            # an unbounded sitemap walk spends the page budget on files. Cap
            # it at a quarter of the budget (45 s at most) and walk on to the
            # pages that actually get stored.
            _sm_cap_s = min(45.0, max(10.0, float(time_budget_s) * 0.25))
            _sm_deadline = t0 + dt.timedelta(seconds=_sm_cap_s)
            sm_results: dict = {}
            for _u in sm_list[:20]:
                if dt.datetime.utcnow() >= _sm_deadline:
                    break
                sm_results[_u] = fetch(client, _u, rps)
            _sm_images = sum(count_image_entries((sm_results.get(u) or {}).get("html") or "")
                             for u in sm_list[:20])
            _sm_urls, child_list, sitemap_seen_any, _sm_issues = sitemap_read(
                sm_list[:20], sm_results, base)
            log.info("run %s: discovery done sitemaps=%s urls=%s elapsed=%.1fs",
                     run.id, len(sm_list), len(sitemap_urls),
                     (dt.datetime.utcnow() - t0).total_seconds())
            sitemap_urls |= _sm_urls
            for _sm_issue in _sm_issues:
                db.add(Issue(crawl_run_id=run.id, **_sm_issue))
            if child_list:
                _ch_fetched = []
                for _u in child_list:
                    if dt.datetime.utcnow() >= _sm_deadline:
                        break
                    _ch_fetched.append(_u)
                ch_results = [fetch(client, u, rps) for u in _ch_fetched]
                _ch_map = dict(zip(_ch_fetched, ch_results))
                child_list = _ch_fetched
                _sm_images += sum(count_image_entries((_ch_map.get(u) or {}).get("html") or "")
                                  for u in child_list)
                _ch_urls, _ch_children, _ch_seen, _ = sitemap_read(
                    child_list, _ch_map, base)
                sitemap_urls |= _ch_urls
                sitemap_seen_any = sitemap_seen_any or _ch_seen
            run.sitemap_images = int(_sm_images)   # R10, read by the audit
            _missing = sitemap_missing_issue(sitemap_seen_any, sm_list)
            if _missing:
                db.add(Issue(crawl_run_id=run.id, **_missing))
            queue.extend(u for u in sorted(sitemap_urls) if u not in queue and u not in seen)

            from concurrent.futures import ThreadPoolExecutor
            pool = ThreadPoolExecutor(max_workers=workers)

            # The first page is always fetched. A run that ends with zero
            # pages teaches nobody anything, and a slow first request used to
            # eat the whole budget before page one landed (project 21,
            # 2026-12-10: 0 of 6 pages, __time_budget__). The grace applies
            # only while nothing has been stored yet.
            FIRST_PAGE_GRACE_S = 60.0
            _stored = {"n": int(getattr(run, "pages_count", 0) or 0)}
            # The page clock starts after discovery, not at t0: robots and the
            # sitemaps are bounded separately (45s at most), and letting them
            # eat the page budget made a declared budget that fits its pages
            # exactly impossible to finish. Measured on project 21 (run 68,
            # 2026-12-10): budget 240s declared, 6 pages at 40s each by the
            # project's own pace, discovery used 41.4s of it.
            t_pages = dt.datetime.utcnow()

            def _left() -> float:
                """Seconds left in the page budget (item 68: the budget used to
                be advisory — checked only between batches, so one batch of
                slow fetches and JS renders could run minutes past it)."""
                grace = FIRST_PAGE_GRACE_S if _stored["n"] == 0 else 0.0
                return (time_budget_s + grace
                        - (dt.datetime.utcnow() - t_pages).total_seconds())

            def crawl_one(u: str):
                """Fetch + (when the HTML looks empty) JS-render, inside the
                worker. The render used to run in the collect loop, so a
                JS-heavy site serialised every page behind one browser.

                The deadline binds here: no fetch starts after the budget is
                gone, and a fetch that starts inside it may not outlive it."""
                left = _left()
                if left <= 0:
                    return u, {"final_url": u, "status": None, "html": "",
                               "load_ms": 0, "redirect_chain": [],
                               "error": "time_budget"}
                result = fetch(client, u, rps, timeout=max(2.0, min(12.0, left)))
                # R49: the raw HTML and the rendered page are two different
                # documents, and the gap between them is the finding.
                result["raw_words"] = raw_word_count(result["html"]) if result["status"] == 200 else 0
                result["rendered_words"] = result["raw_words"]
                if result["status"] == 200 and use_js and looks_empty(result["html"]):
                    left = _left()
                    if left > 2:
                        rendered = render_with_playwright(
                            result["final_url"], timeout_ms=int(min(15.0, left) * 1000))
                        if rendered:
                            result["html"] = rendered
                            result["js_rendered"] = True
                            result["rendered_words"] = len(visible_text(rendered).split())
                return u, result

            # `seen` already holds every page the run stored before this job,
            # so the chunk limit has to count the pages fetched NOW: with
            # len(seen) the second chunk of a 10-page chunk saw ten stored pages
            # and exited without fetching one (run 79, 2026-12-12: five jobs,
            # still 10 of 40).
            _new = {"n": 0}

            while queue and _new["n"] < max_pages:
                if _left() <= 0:
                    # A plain attribute here died in _finalize_run's rollback,
                    # so a budget cut was recorded as a clean 'done' with no
                    # error: the UI said finished and the resume button (which
                    # keys off __time_budget__) never appeared.
                    outcome_err = "__time_budget__"
                    break
                batch: list[str] = []
                while queue and len(batch) < workers * 2 and _new["n"] < max_pages:
                    u = normalize_url(queue.pop(0))
                    if u in seen or not same_host(u, base) or is_excluded_path(u):
                        continue
                    seen.add(u)
                    if not rp.can_fetch(USER_AGENT, u):
                        continue
                    batch.append(u)
                    _new["n"] += 1
                if not batch:
                    continue
                results = ([crawl_one(u) for u in batch] if workers <= 1
                           else list(pool.map(crawl_one, batch)))
                refused = None
                for url, result in results:
                    if refused_by_site(result):
                        refused = (url, result.get("status"))
                        break
                    if result.get("error") == "time_budget":
                        # never fetched: the budget ran out first. Keep the URL
                        # for the resume and record no fetch error (item 68).
                        queue.insert(0, url)
                        continue
                    _record_fetch_issue(db, run.id, url, result)
                    js_rendered = bool(result.get("js_rendered"))
                    html = result["html"]
                    if result["status"] == 200 and html:
                        data = extract_page(html, result["final_url"], base)
                        page = Page(
                            crawl_run_id=run.id, url=_clip(url),
                            final_url=_clip(result["final_url"]),
                            status_code=result["status"], title=data["title"],
                            meta_description=data["meta_description"], h1=data["h1"],
                            h1_count=data["h1_count"], canonical=_clip(data["canonical"]),
                            robots_meta=data["robots_meta"], word_count=data["word_count"],
                            lang=data["lang"], load_ms=result["load_ms"],
                            schema_json={"items": data["schema_json"], "valid": data["schema_valid"],
                                         "error": data.get("schema_error", ""),
                                         "hreflangs": data["hreflangs"], "mixed_content": data["mixed_content"]},
                            internal_links=data["internal_links"],
                            images_without_alt=data["images_without_alt"],
                            content_hash=data["content_hash"], shingles=data["shingles"],
                            extras=_with_render_signal(
                                data.get("extras"), result.get("raw_words"),
                                result.get("rendered_words"), js_rendered),
                            from_sitemap=url in sitemap_urls,
                            redirect_chain=result["redirect_chain"], js_rendered=js_rendered)
                        db.add(page)
                        _stored["n"] += 1
                        for link in data["internal_links"]:
                            nl = normalize_url(link)
                            if nl not in seen and nl not in queue:
                                queue.append(nl)
                    elif result["status"]:
                        db.add(Page(crawl_run_id=run.id, url=_clip(url), status_code=result["status"],
                                    redirect_chain=result["redirect_chain"]))
                    # Item 90: the raw HTML is up to 2MB a page and nothing reads
                    # it after extract_page() has pulled the fields out. Holding
                    # the batch's pages meant a few hundred MB of strings that
                    # outlived their use (measured 2026-12-06).
                    result["html"] = ""
                    result["rendered_words"] = result.get("rendered_words")
                if refused:
                    # One clear issue instead of a page-by-page pile of 403s,
                    # and the run stops here: the site said no (parent,
                    # 2026-12-08).
                    db.add(Issue(crawl_run_id=run.id, check_id="crawl_refused",
                                 severity="critical",
                                 details={"url": refused[0],
                                          "status": refused[1]}))
                    outcome_err = "__site_refused__"
                    db.commit()
                    break
                # per-batch watchdog heartbeat + progress commit (the old
                # %10 conditional could skip every commit on small crawls)
                run.last_activity_at = dt.datetime.utcnow()
                # checkpoint the frontier with every batch: a deploy or a crash
                # resumes from here, not from page one
                run.frontier = [u for u in queue if u not in seen][:20000]
                hb_progress(run.id)
                _set_pages_count(db, run)
                db.commit()
                log.info("run %s: committed pages=%s elapsed=%.1fs",
                         run.id, run.pages_count,
                         (dt.datetime.utcnow() - t0).total_seconds())
                # Item 90 (measured 2026-12-06): after the commit the batch's
                # rows are no longer needed, but the session's identity map kept
                # every Page it had written - 1000 pages of shingles, link lists
                # and schema JSON is most of the 370MB that then refused the next
                # audit at the door. Let the written rows go, and hand the heap
                # back to the OS every 25 pages (trim walks the arenas, so doing
                # it per page costs more than it saves).
                try:
                    for _obj in list(db.identity_map.values()):
                        if isinstance(_obj, Page):
                            db.expunge(_obj)
                except Exception:  # noqa: BLE001 - housekeeping must never stop a crawl
                    pass
                if len(seen) % 25 < len(batch):
                    try:
                        from app.core import memlog as _mem90
                        _mem90.trim()
                        _mem90.note("crawl trim", f"run={run.id} pages={len(seen)}")
                    except Exception:  # noqa: BLE001
                        pass
                # live checklist: the page counter the screen polls
                _pg.crawl(run.id, len(seen), _scan_cap)
            pool.shutdown(wait=False)
        if finalize:
            outcome = "done"
    except Exception as e:  # never lose the run
        outcome, outcome_err = "failed", str(e)[:500]
    _hb.__exit__(None, None, None)
    try:
        from app.core import memlog as _mem_p
        _mem_p.note("crawl done", f"run={run.id} pages={len(seen)} mb={_mem_p.current_mb()}")
    except Exception:  # noqa: BLE001 - reporting must never break a crawl
        pass
    # the caller's audit gate needs the crawl's own verdict, not the row's
    # status: a watchdog flip must not decide whether the pages get checked
    run._crawl_outcome = outcome
    landed = _finalize_run(db, run, outcome, outcome_err)
    if run.status == "done" and landed:
        _prune_old_runs(db, project.id)
    return run

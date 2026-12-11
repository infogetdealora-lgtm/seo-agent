"""Run all registered checks over a crawl run and store issues."""
import datetime as dt
import json

from sqlalchemy import func
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session
from app.db.models import Page, Issue, CrawlRun, Alert, PageSpeedResult
from .base import Ctx, REGISTRY
from . import checks  # noqa: F401  (registers everything)
from .checks.core_web_vitals import payload_from_row
from app.core.visual import checks as _visual_checks  # noqa: F401  (registers titles)
from app.config import get_settings

# The container's process memory above which an audit must not start: measured
# 2026-12-06, the audit that began at 243MB finished at 363MB, and the one that
# began at 438MB died as soon as Chromium launched. 350 leaves the room the
# second half of an audit needs (Fathi, item 81).
AUDIT_START_MAX_MB = 350.0


def _mark_visual_stop(db: Session, run: CrawlRun, code: str, detail: str) -> None:
    """Say in the run row and in the error log why the browser phase stopped.

    Run 45 died inside the visual phase and left no "audit end" line and no
    reason: the phase was cut and nothing said so (Fathi, items 85 and 86,
    2026-12-06). The marker in run.error is what the UI reads; the debug row is
    what a human reads.
    """
    from app.core import debuglog as _dl
    _dl.record_error(RuntimeError(code), where="audit_visual",
                     path=f"run={run.id}", method="BG", extra=detail[:200])
    try:
        if not run.error or run.error in ("__audit_budget__",):
            run.error = code
            db.add(run)
            db.commit()
    except Exception:  # noqa: BLE001 - a marker must never break the audit
        pass


def refuses_to_start(start_mb, cap) -> bool:
    """Should the audit refuse to start? A cap of None means "no guard here"."""
    return cap is not None and start_mb is not None and start_mb >= float(cap)


def over_memory_cap(current_mb, cap) -> bool:
    """Is the audit past the memory ceiling it may run under?

    A cap of None means this machine has room to spare (memlog.guard_cap only
    returns a number on the small instance), so nothing is enforced there.
    """
    return cap is not None and current_mb is not None and float(current_mb) >= float(cap)


def memory_stop_line(run_id, index: int, total: int, mb, cap) -> str:
    """The one log line that says why an audit stopped short (item 89).

    993 of 1000 pages and 0 of 110 checks were lost on 2026-12-06 with only
    "audit refused" in the log and no reason a human could act on.
    """
    return (f"audit stopped: rss {mb}MB > cap {cap}MB "
            f"at check {index}/{total} run={run_id}")


def run_audit(db: Session, run: CrawlRun, base_url: str, mode: str = "weekly") -> int:
    """mode='manual' (user pressed "scan"): short link-probe budget so the
    result lands in minutes; the polite full pass stays in the weekly run."""
    from app.core import memlog as _mem
    # A process that already ran an audit does not give the memory back, so a
    # second one starts near the ceiling and dies at the browser (run 45 began
    # at 438MB RSS). Past this much, refuse to start and say so instead of
    # walking into the kill: the service needs a restart first (Fathi, item 81,
    # 2026-12-06).
    # Item 90 (2026-12-06): the gate used to measure a high-water mark. Run 49
    # was refused at rss 370.9MB with cap 350 while the process was idle: the
    # memory was still reachable but the heap had never been handed back. Trim
    # and collect first, then measure - the ceiling should judge what the audit
    # will actually run with, not what the last one left behind.
    _before_mb = _mem.current_mb()
    _cap_probe = _mem.guard_cap(AUDIT_START_MAX_MB)
    # Only pay for the collection when it can change the verdict: a full gc plus
    # malloc_trim on every audit start cost the suite 4x its run time (measured
    # 2026-12-06), and a process already under the ceiling has nothing to hand
    # back.
    if over_memory_cap(_before_mb, _cap_probe):
        _mem.gc_now()
        _mem.trim()
    _start_mb = _mem.current_mb()
    _mem.note("audit start mem",
              f"run={run.id} before={_before_mb} after={_start_mb} "
              f"limit={_mem.limit_mb()}")
    # The cap is a number measured on the 512MB instance; on a machine with a
    # big limit it would refuse an audit that has room to spare, so it only
    # applies where the limit is small or unknown (memlog.guard_cap).
    _start_cap = _mem.guard_cap(AUDIT_START_MAX_MB)
    if refuses_to_start(_start_mb, _start_cap):
        _mem.note("audit refused",
                  f"run={run.id} mb={_start_mb} cap={_start_cap} "
                  f"limit={_mem.limit_mb()}")
        (db.query(CrawlRun)
         .filter(CrawlRun.id == run.id)
         .update({"status": "failed", "error": "__needs_restart__",
                  "finished_at": dt.datetime.utcnow()},
                 synchronize_session=False))
        db.commit()
        return 0
    _mem.note("audit start", f"run={run.id}")
    all_pages = db.query(Page).filter_by(crawl_run_id=run.id).all()
    _mem.note("audit pages loaded", f"run={run.id} pages={len(all_pages)}")
    # The Core Web Vitals checks read the last PageSpeed measurement the
    # project already has (knowledge base R27/R28). Read it here, before the
    # connection is released, so the audit never opens one of its own.
    pagespeed = _load_pagespeed(db, run.project_id)
    # release the pooled connection before the long link-probe pass: Neon/SSL
    # drops idle connections, and a held one died mid-audit (BUG-CRAWL3).
    # expire_on_commit=False keeps the loaded rows usable.
    db.commit()
    settings = get_settings()
    if mode == "manual":
        settings = settings.model_copy(update={
            "link_probe_max": min(settings.link_probe_max, settings.link_probe_max_manual),
            "link_probe_max_seconds": settings.link_probe_max_seconds_manual})
    # A crawl that stopped at its page cap has not seen the whole site: the
    # site-wide checks have to say "cannot tell" instead of "missing"
    # (measured 2026-12-10 on project 20: /about-us/ answers 200 and the scan
    # still called it missing on a 40-of-40 capped crawl).
    # The cap that actually stopped the crawl is often the project's own
    # override, not MAX_CRAWL_PAGES: project 20 runs 40 pages on purpose, and
    # reading only the environment default made a capped run look complete, so
    # the site-wide checks kept calling /about/ missing on a site that answers
    # 200 there (measured 2026-12-12: GEO trust pillar 96 -> 88 for that
    # reason alone).
    _cap = int(getattr(run, "queue_cap", 0) or 0)
    if not _cap:
        try:
            from app.core.crawler.cap import crawl_cap as _crawl_cap
            from app.db.models import Project as _Project
            _proj = db.get(_Project, run.project_id)
            if _proj is not None:
                _cap = int(_crawl_cap(db, None, _proj) or 0)
        except Exception:  # noqa: BLE001 - the cap must never break an audit
            _cap = 0
        _cap = _cap or int(getattr(settings, "max_crawl_pages", 0) or 0)
    # URLs still on the frontier mean the crawl stopped before the site ran
    # out: the same "cannot tell" applies when a time budget, not a page cap,
    # ended the run (project 20 stopped at 37 of 40 pages on its budget).
    _left = [u for u in (getattr(run, "frontier", None) or [])
             if u != "__audit_phase__"]
    _partial = bool((_cap and len(all_pages) >= _cap) or _left)
    ctx = Ctx(pages=[p for p in all_pages if p.status_code == 200],
              all_pages=all_pages, base_url=base_url, settings=settings,
              pagespeed=pagespeed,
              robots_text=(getattr(run, "robots_text", "") or ""),
              sitemap_images=int(getattr(run, "sitemap_images", 0) or 0),
              partial_crawl=_partial)
    found = []
    unsaved: list[dict] = []  # measured but not yet written (dead connection)
    from app.core.heartbeat import progress as _hp
    from app.core import progress as _pg
    _pg.audit_start(run.id, len(ctx.pages))
    # A restart (deploy, crash, a recycled dyno) empties the in-memory
    # checklist; the run row kept what it had already measured, so put it back
    # before the first check runs (Fathi, item 78, 2026-12-06). Read the
    # checkpoint first: the write below replaces it.
    _ckpt = _pg.saved_from(run) or {}
    _pg.restore(run.id, _ckpt)
    # The audit gets its own wall-clock ceiling (Fathi, 2026-12-05: 68 checks +
    # 20 link probes ran 5 minutes after a 5-second crawl). Stopping early is
    # recorded, not hidden: the run comes back Incomplete with the checks that
    # did not run, so nobody reads a partial audit as a finished one.
    import time as _time
    budget = (getattr(settings, "audit_budget_s_manual", 120) if mode == "manual"
              else getattr(settings, "audit_budget_s", 240))
    # A whole scan should finish its checks, not drop the last 31 because the
    # clock ran out (Ahmed, 2026-12-05): each check gets its own ceiling and
    # only the one that hangs is skipped. The total budget stays as the last
    # resort for a run that is hopelessly slow.
    per_check = float(getattr(settings, "audit_check_timeout_s", 8) or 8)
    # The shared link-probe pass is one check that costs ~120s by design: 20
    # targets at 6s spacing, capped at link_probe_max_seconds_manual. An 8s
    # ceiling cut it on every run, and because the abandoned thread never
    # filled Ctx._run_cache the other three link ids each started the whole
    # pass again — four passes at a stranger's server for one answer (Fathi,
    # item 76, 2026-12-05).
    _LINK_IDS = {"internal_broken_link", "arabic_link_dead",
                 "arabic_slug_mismatch", "link_unverified"}
    link_check_s = float(getattr(settings, "link_probe_max_seconds_manual", 150)
                         if mode == "manual"
                         else getattr(settings, "link_probe_max_seconds", 1800))
    # 0 or None used to mean "no ceiling" and the phase ran forever: on the
    # live build a 16-page audit was still running after 10 minutes with the
    # budget configured (Fathi, 2026-12-05). A missing or zero value now falls
    # back to the default instead of disabling the guard.
    if budget is None or float(budget) == 0:
        budget = 120 if mode == "manual" else 240
    budget = float(budget)
    _pg.budget(run.id, budget)  # the screen says which ceiling it ran under
    _save_checkpoint(db, run, _pg)
    t_audit = _time.monotonic()
    skipped: list[str] = []
    mem_stop = None  # (elapsed_s, rss_mb, cap_mb) when the memory ceiling ended it
    from concurrent.futures import ThreadPoolExecutor, TimeoutError as _FTimeout
    _pool = ThreadPoolExecutor(max_workers=1)  # one slow check cannot hang the phase
    # The checks a previous scan had no time for run first, and the rest of
    # the registry follows them. Rotating the order (instead of skipping ahead
    # to the pointer) means a scan that runs out of time again loses a
    # different, smaller slice, so every scan ends up covering everything
    # (Ahmed, 2026-12-05).
    resume_from = getattr(run, "audit_resume_from", None)
    order = list(REGISTRY.values())
    # The shared link-probe pass is the one check that can eat minutes (20
    # targets with spacing). It used to sit in registry order and starve the
    # fast checks behind it, so a 25-page scan spent its whole budget there and
    # finished with __audit_budget__ and two checks never run (measured on
    # project 24, 2026-12-07: 45 checks done, then 6 minutes inside
    # arabic_link_dead). Cheap checks first, the probe last.
    _probe = {"internal_broken_link", "arabic_link_dead",
              "arabic_slug_mismatch", "link_unverified"}
    order = [c for c in order if c.check_id not in _probe] + \
            [c for c in order if c.check_id in _probe]
    if resume_from:
        idx = next((i for i, c in enumerate(order) if c.check_id == resume_from), None)
        if idx:
            order = order[idx:] + order[:idx]
    # The browser checks sit in the registry but have nothing to run in this
    # loop (their issues come from the visual phase below). Counting them here
    # showed 17 checks as "done" for minutes and then flipped them to skipped:
    # 62/6 live, 45/23 final (Fathi, item 71/76). They stay pending until the
    # visual phase resolves them.
    from app.core.visual.checks import VISUAL_IDS as _VIS_SET
    _vis = set(_VIS_SET)
    # Say out loud that they are queued, not running: the live counter used to
    # read 45 done / 6 skipped for the whole text phase and jump to 45/23 at the
    # end, so the person watching could not tell 17 checks were still coming
    # (Fathi, item 76, 2026-12-05).
    for cid in _vis:
        _pg.check_waiting(run.id, cid, "بعد التحليل النصي")
    # A resumed audit does not redo what the interrupted attempt already
    # measured: those checks keep their state and their issues, and the counter
    # carries on from where it stopped instead of climbing from zero again.
    # Read from the run's own checkpoint, not from the live store: the store is
    # shared memory, and a check this run never reached is not this run's result.
    _settled = {c["id"] for c in (_ckpt.get("checks") or [])
                if c.get("state") in (_pg.DONE, _pg.FAILED)}
    _save_checkpoint(db, run, _pg)
    # What this run itself has measured. Read back from the run's own
    # checkpoint, never from the live store: the store is shared memory and a
    # check another run touched is not this run's result (item 78).
    _measured = set(_settled)
    max_passes = max(1, int(getattr(settings, "audit_max_passes", 3) or 3))
    passes_used = 0
    for _pass_no in range(1, max_passes + 1):
        passes_used = _pass_no
        t_audit = _time.monotonic()
        ran_out = False
        deferred = False
        _done_this_pass = 0
        for check in order:
            if check.check_id in _vis:
                continue
            if check.check_id in _settled:
                continue
            left = budget - (_time.monotonic() - t_audit)
            if left <= 0:
                # Item 90 (2026-12-06): running out of clock no longer
                # throws checks away. The pass stops here, the
                # checkpoint keeps what it measured, and the next pass
                # starts with a fresh budget on what is left.
                ran_out = True
                break
            ceiling = link_check_s if check.check_id in _LINK_IDS else per_check
            # A link-probe check runs one shared 20-target pass (~13s a target
            # on the live build, ~260s for the whole pass). Starting it with
            # less clock than its own ceiling throws the pass away: the killed
            # thread never fills the shared cache, so the next attempt probes
            # the same targets again from the first one (run 55, 2026-12-10:
            # 108/110 and __audit_budget__, the two link checks skipped). Defer
            # it instead: the next pass starts it first with a full budget.
            if (check.check_id in _LINK_IDS and left < ceiling
                    and _pass_no < max_passes):
                deferred = True
                continue
            _hp(run.id)
            _pg.check_start(run.id, check.check_id)
            try:
                # The check itself gets the time that is left: a network call with
                # no timeout inside a check used to overrun the whole budget while
                # the loop was waiting on it (Fathi, 2026-12-05).
                fut = _pool.submit(check.issues, ctx)
                got = fut.result(timeout=max(1.0, min(ceiling, left)))
            except _FTimeout:
                # The worker is still stuck inside this check. With one worker the
                # next checks queued behind it and each timed out too (cascade of
                # skips, bug 71): abandon that thread and give the rest a fresh one.
                _pool.shutdown(wait=False, cancel_futures=True)
                _pool = ThreadPoolExecutor(max_workers=1)
                skipped.append(check.check_id)
                _pg.check_skip_time(run.id, check.check_id, "audit budget")
                if check.check_id in _LINK_IDS:
                    # Every link id rides the same probe pass, and the thread
                    # just abandoned never fills the shared cache: the others
                    # would probe the same targets again and one of them was
                    # left 'running' forever on run 55 (2026-12-10). Name them
                    # here; a later pass can still clear them.
                    for _cid in _LINK_IDS - {check.check_id}:
                        if _cid not in _measured and _cid not in skipped:
                            skipped.append(_cid)
                            _pg.check_skip_time(run.id, _cid, "audit budget")
                _save_checkpoint(db, run, _pg)
                continue
            except Exception as e:  # noqa: BLE001
                # One broken check must not kill the whole scan: mark it ⚠️ on the
                # live checklist, log it, and let the remaining checks run.
                _pg.check_fail(run.id, check.check_id, str(e)[:200])
                _save_checkpoint(db, run, _pg)
                try:
                    from app.core.debuglog import record_error
                    record_error(e, where="audit check", path=check.check_id, method="BG")
                except Exception:
                    pass
                continue
            found.extend(got)
            # The issues land before the counter moves. Writing them only after all
            # 68 checks meant a restart in the middle lost every result and the
            # resumed audit began from zero (Fathi, item 78, 2026-12-06).
            if not _write_issues(db, run.id, got):
                unsaved.extend(got)
            _pg.check_done(run.id, check.check_id, len(got))
            _measured.add(check.check_id)
            _save_checkpoint(db, run, _pg)
            # Hand the heap back and look at where we are (item 89). The audit that
            # died on 2026-12-06 read rss_mb=370.9 at page 993 with 0/110 checks
            # run and left nothing behind; a run that is over the ceiling now stops
            # in order, keeps every issue it already wrote, and says the number.
            _ran = len(_settled) + order.index(check) + 1
            # Trimming on every check costs more than it saves (malloc_trim walks
            # the arenas); every fifth check is often enough to stay under the cap.
            if _ran % 5 == 0 or _ran == len(order):
                _mem.trim()
                _mem_mb = _mem.current_mb()
            else:
                _mem_mb = _mem.current_mb()
            if _ran % 100 == 0:
                _mem.note("audit progress",
                          f"run={run.id} checks={_ran}/{len(order)} mb={_mem_mb}")
            _mem_cap = _mem.guard_cap(float(getattr(settings, "audit_max_rss_mb", 350) or 350))
            if over_memory_cap(_mem_mb, _mem_cap):
                mem_stop = (_time.monotonic() - t_audit, _mem_mb, _mem_cap)
                _mem.note("audit stopped",
                          f"run={run.id} rss={_mem_mb} cap={_mem_cap} "
                          f"check={check.check_id} done={_ran}/{len(order)}")
                try:
                    from app.core.debuglog import record_error as _rec
                    _rec(RuntimeError("audit memory"), where="audit memory",
                         path=f"run={run.id}", method="BG",
                         extra=memory_stop_line(run.id, _ran, len(order),
                                                _mem_mb, _mem_cap))
                except Exception:  # noqa: BLE001 - reporting must never break the audit
                    pass
                skipped.extend(c.check_id for c in order
                               if c.check_id not in _vis and c.check_id not in _settled
                               and c.check_id != check.check_id
                               and c.check_id not in skipped)
                for cid in list(skipped):
                    _pg.check_skip(run.id, cid, "audit memory")
                break
        # A pass that timed a check out has something left to try: spend another
        # pass (fresh budget) on it instead of closing the run short. Only a
        # pass that skipped nothing and deferred nothing is really finished.
        if mem_stop or (not ran_out and not skipped and not deferred):
            break
        # What is still unmeasured: a check that finished keeps its result and
        # is not redone in the next pass.
        order = [c for c in order if c.check_id not in _vis and c.check_id not in _measured]
        if not order:
            break
        _mem.note("audit pass", f"run={run.id} pass={_pass_no} left={len(order)}")
        _save_checkpoint(db, run, _pg)
    # A check that timed out in one pass and finished in a later one is done,
    # not skipped: the run is only short if something is still unmeasured.
    skipped = [cid for cid in dict.fromkeys(skipped) if cid not in _measured]
    if ran_out:
        # Every pass was used and the clock still ran out. A partial audit must
        # never read as finished (item 90): mark what never ran, so the run comes
        # back Incomplete with its own list instead of a silent green tick.
        for c in order:
            if c.check_id in _vis or c.check_id in _settled or c.check_id in skipped:
                continue
            skipped.append(c.check_id)
            _pg.check_skip_time(run.id, c.check_id, "audit budget")
        _mem.note("audit passes spent", f"run={run.id} passes={passes_used} left={len(skipped)}")
        _save_checkpoint(db, run, _pg)
    _pool.shutdown(wait=False, cancel_futures=True)
    _hp(run.id)
    _mem.note("audit text done", f"run={run.id} skipped={len(skipped)}")
    try:
        run.audit_resume_from = skipped[0] if skipped else None
        run.audit_skipped = len(skipped)
        db.commit()
    except Exception:  # noqa: BLE001 - reporting must never break the audit
        db.rollback()
    if skipped:
        # the ceiling is the reason the audit is short, and the caller turns it
        # into run.error = "__audit_budget__" so the UI says Incomplete
        run.error = "__audit_memory__" if mem_stop else "__audit_budget__"
        try:
            from app.core.debuglog import record_error
            record_error(RuntimeError("audit budget reached"),
                         where="audit budget", path=f"run={run.id}", method="BG",
                         extra=f"budget={budget}s skipped={len(skipped)} first={skipped[0]}")
        except Exception:
            pass
    # What the browser sees (2026-12-05): the HTML checks above cannot judge a
    # box that overflows, grey-on-grey text or a grid that breaks at 320px.
    # Optional and never fatal: no browser, a timeout or a blocked page leaves
    # the text audit exactly as it was.
    _n_pages = len(ctx.pages)
    if not (getattr(settings, "visual_audit", True) and ctx.pages):
        for cid in _vis:  # the browser phase will not run: say so, never leave them pending
            _pg.check_skip(run.id, cid, "no visual phase")
    if getattr(settings, "visual_audit", True) and ctx.pages:
        from app.core.visual import runner as _vrunner
        from app.core.visual.checks import VISUAL_IDS as _vid
        try:
            cap = (getattr(settings, "visual_max_pages_manual", 1) if mode == "manual"
                   else getattr(settings, "visual_max_pages", 3))
            # The audit as a whole stops at budget + 30s: the text checks have
            # their own budget, and the browser phase after them used to run
            # on a separate 240s clock (Fathi, 2026-12-05, bug 69).
            total_cap = budget + float(getattr(settings, "audit_visual_extra_s", 30) or 30)
            left_total = total_cap - (_time.monotonic() - t_audit)
            # The browser phase gets 30s, not "whatever the text checks left":
            # when they finish in 35s it used to take the other 115s of the
            # ceiling every time (measured: 152s total on runs 38 and 40, item 76).
            left_total = min(left_total, float(getattr(settings, "audit_visual_extra_s", 30) or 30))
            if left_total < 5:
                for cid in _vid:
                    _pg.check_skip_visual(run.id, cid, "visual budget")
                raise _VisualSkipped()
            # Measured on live (run 38): the visual phase took ~125s against a
            # 30s allowance, because browser launch/close and a stuck page sit
            # outside its own between-pages clock. A hard wall here: past the
            # ceiling the phase is abandoned and its checks count as skipped.
            # Read the ORM rows on this thread: the worker must not touch the session.
            # Only the pages the browser will actually render cross over, and
            # the other ~999 are let go first: the live curve showed 386.2MB
            # already spent when the text checks ended, so the browser had no
            # headroom left on a 512MB box (Fathi, item 81, 2026-12-06).
            _vpages = _vrunner._pages_to_render(ctx.pages, cap)
            for _p in _vpages:
                getattr(_p, "url", None)
            ctx.pages = _vpages
            ctx.all_pages = []
            ctx.__dict__.pop("_run_cache", None)
            all_pages = None
            _mem.gc_now()
            _mem.note("pages released", f"run={run.id} kept={len(_vpages)} of {_n_pages}")
            _snap: dict = {"pages": 0, "issues": []}
            _mem.note("visual start", f"run={run.id} cap={cap}")
            _used: dict = {}
            if getattr(settings, "visual_subprocess", True):
                # A child process of its own: the audit is already at 332.8MB
                # when the text checks end, and the same process can never hold
                # both (run 46, 2026-12-06).
                vfound, measured = _vrunner.run_visual_isolated(
                    _vpages, settings=settings, max_pages=cap,
                    max_seconds=max(1.0, left_total - 2), used=_used)
            else:
                vfound = _run_with_deadline(
                    lambda: _vrunner.run_visual_audit(
                        _vpages, settings=settings, max_pages=cap,
                        max_seconds=max(1.0, left_total - 2), snapshot=_snap),
                    left_total)
                vfound, measured = _visual_findings(vfound, _snap)
            run.visual_viewports = (_used.get("viewports")
                                    or getattr(settings, "visual_viewports", "")
                                    or "default")[:60]
            if not measured:
                # Why it measured nothing matters: the guard cutting the phase is
                # not the same as a browser that failed, and the log says which.
                _over, _mb = _vrunner._rss_over(_vrunner.MEM_GUARD_MB)
                _why = "visual guard" if _over else "visual budget"
                if _over:
                    _mark_visual_stop(db, run, "__visual_guard__",
                                      f"mb={_mb} guard={_vrunner.MEM_GUARD_MB} "
                                      f"pages={len(_vpages)}")
                for cid in _vid:
                    _pg.check_skip_visual(run.id, cid, _why)
                raise _VisualSkipped()
            found.extend(vfound)
            if not _write_issues(db, run.id, vfound):
                unsaved.extend(vfound)
            for cid in _vid:
                _pg.check_done(run.id, cid, sum(1 for i in vfound if i.get("check_id") == cid))
            _save_checkpoint(db, run, _pg)
            _mem.note("visual done", f"run={run.id} issues={len(vfound)}")
        except _VisualSkipped:
            pass
        except Exception as e:  # noqa: BLE001 - the text audit must still finish
            # The exception goes to the log with the run id: a phase that dies
            # silently is what cost us run 45's evidence (item 85).
            _mark_visual_stop(db, run, "__visual_failed__",
                              f"{type(e).__name__}: {e}"[:200])
            for cid in _vid:  # never leave a visual check sitting at ⏳
                _pg.check_fail(run.id, cid, str(e)[:120])
    _hp(run.id)
    _pg.finish(run.id)
    _save_checkpoint(db, run, _pg)
    t_post = _time.monotonic()
    _phase = {"checks_visual_s": round(t_post - t_audit, 1)}

    if unsaved:  # a check whose write hit a dead connection: retry the rest now
        _write_issues(db, run.id, unsaved)
    _phase["write_s"] = round(_time.monotonic() - t_post, 1)
    _mem.note("audit end", f"run={run.id} issues={len(found)}")
    count = len(found)
    # Instant alert on NEW weekly link-check items (Sherif/Hossam): any
    # internal 404 / dead Arabic link / slug mismatch that was not in the
    # previous comparable run raises an Alert row for the dashboard.
    try:
        diff = diff_with_previous(db, run)
        fresh = [(c, u) for c, u in diff["new"]
                 if c in _LINK_ALERT_CHECKS and u]
        for check_id, url in fresh[:_LINK_ALERT_MAX]:
            db.add(Alert(project_id=run.project_id, type=check_id,
                         payload={"url": url, "run_id": run.id}))
        if len(fresh) > _LINK_ALERT_MAX:  # Kareem note 4: aggregate the rest
            db.add(Alert(project_id=run.project_id, type="link_alert_summary",
                         payload={"extra": len(fresh) - _LINK_ALERT_MAX,
                                  "run_id": run.id}))
        db.commit()
    except Exception:
        db.rollback()
    _phase["post_total_s"] = round(_time.monotonic() - t_post, 1)
    try:  # measured, not guessed (bug 71): where the audit's time goes
        from app.core.debuglog import record_error
        record_error(RuntimeError("audit timing"), where="audit timing", path=f"run={run.id}",
                     method="BG", extra=f"{_phase} issues={len(found)} pages={_n_pages}")
    except Exception:
        pass
    # Let go of what this audit measured before the next one starts. Run 45
    # began its audit at 438MB RSS because run 44's results were still resident
    # in the same process, and that is what killed it: the check cache holds
    # every result and `found` held 5593 issue dicts (measured 2026-12-06).
    try:
        ctx.__dict__.get("_run_cache", {}).clear()
        ctx.pages, ctx.all_pages = [], []
        found.clear()
        unsaved.clear()
        _mem.gc_now()
        _mem.note("audit released", f"run={run.id} issues={count}")
    except Exception:  # noqa: BLE001 - releasing must never break the audit
        pass
    return count


def _load_pagespeed(db: Session, project_id: int):
    """The newest finished PageSpeed measurement for this project, flattened.

    Missing, running, failed or unreadable rows all mean the same thing to the
    checks: nothing was measured, say so (`cwv_not_measured`)."""
    try:
        row = (db.query(PageSpeedResult)
               .filter_by(project_id=project_id, status="done")
               .order_by(PageSpeedResult.id.desc()).first())
        if not row:
            return None
        return payload_from_row(row)
    except Exception:  # noqa: BLE001 - a missing measurement must not stop a scan
        return None


def _save_checkpoint(db: Session, run: CrawlRun, _pg) -> None:
    """Persist the live checklist on the run row.

    The checklist itself stays in memory (the screen polls every 1.5s and must
    not hammer the DB), but the state it reached is written here so a restart
    can restore it instead of showing «68 مستنيين» over a run that had already
    measured 35 checks (Fathi, item 78, 2026-12-06)."""
    try:
        snap = _pg.snapshot(run.id)
        if snap is None:
            return
        run.live_checks = json.dumps(snap, ensure_ascii=False)
        db.commit()
    except Exception:  # noqa: BLE001 - a checkpoint must never break the audit
        db.rollback()


def _write_issues(db: Session, run_id: int, issues: list[dict]) -> bool:
    """Write one check's issues now, replacing that check's earlier rows.

    Results used to be written once, after all 68 checks: a restart in the
    middle lost every one of them and the resumed audit started from zero.
    Replacing per check keeps a re-run of the same check idempotent."""
    if not issues:
        return True
    ids = {i["check_id"] for i in issues}

    def _rows():
        for issue in issues:
            db.add(Issue(crawl_run_id=run_id, page_id=issue.get("page_id"),
                         check_id=issue["check_id"], severity=issue["severity"],
                         details=issue.get("details")))

    for attempt in (1, 2):
        try:
            (db.query(Issue)
             .filter(Issue.crawl_run_id == run_id, Issue.check_id.in_(ids))
             .delete(synchronize_session=False))
            _rows()
            db.commit()
            return True
        except DBAPIError:
            # connection died while probing: one retry on a fresh connection
            db.rollback()
            if attempt == 2:
                return False
    return False


def _visual_findings(vfound, snap) -> tuple[list[dict], bool]:
    """What the browser phase really measured, and whether it measured at all.

    The phase used to be abandoned at the wall with all 17 visual checks marked
    skipped, even though it had already rendered pages: one rendered page
    evaluates every visual check, so the findings it produced are real results.
    Skipped now means only "the browser never rendered a page" (item 76,
    Fathi 2026-12-05)."""
    if vfound is not None:
        return list(vfound), True
    if isinstance(snap, dict) and snap.get("pages"):
        return list(snap.get("issues") or []), True
    return [], False


def _run_with_deadline(fn, seconds: float):
    """Run fn in a worker thread; return its result, or None once `seconds`
    have passed (the thread is abandoned, it cannot hold the audit)."""
    from concurrent.futures import ThreadPoolExecutor, TimeoutError as _T
    pool = ThreadPoolExecutor(max_workers=1)
    try:
        return pool.submit(fn).result(timeout=max(1.0, seconds))
    except _T:
        return None
    finally:
        pool.shutdown(wait=False, cancel_futures=True)


class _VisualSkipped(Exception):
    """No time left for the browser phase; its checks are marked skipped."""


_FETCH_CHECKS = {"fetch_error", "broken_link", "redirect", "redirect_chain"}
_NEAR_DUP = "near_duplicate"
_LINK_ALERT_CHECKS = {"internal_broken_link", "arabic_link_dead",
                      "arabic_slug_mismatch"}
_LINK_ALERT_MAX = 20  # per crawl run; overflow collapses into one summary row


_DIFF_CACHE: dict = {}
_DIFF_CACHE_MAX = 64


def diff_with_previous(db: Session, run: CrawlRun) -> dict:
    """Cached per finished run: a done crawl never changes, so the second and
    later page views reuse the first answer (Fathi, 2026-12-07)."""
    # The engine is part of the key: two databases can hold a run with the
    # same id (tests build one per case), and a stale answer would be wrong.
    try:
        _bind = db.get_bind()
    except Exception:
        _bind = None
    key = (id(_bind), run.project_id, run.id)
    hit = _DIFF_CACHE.get(key)
    if hit is not None:
        return hit
    out = _diff_uncached(db, run)
    if len(_DIFF_CACHE) >= _DIFF_CACHE_MAX:
        _DIFF_CACHE.clear()
    _DIFF_CACHE[key] = out
    return out


def _diff_uncached(db: Session, run: CrawlRun) -> dict:
    """Re-crawl diff: which (check_id, url) pairs are new vs fixed.

    Only pages comparable in BOTH runs enter the diff: a content issue is
    'fixed' only when the same page was crawled OK (HTTP 200) in both runs
    and the issue is gone; a fetch-level issue compares pages seen in both
    runs regardless of status. Pages that dropped out of the sample or
    failed to fetch are unknown, never 'fixed'. Near-duplicates are counted
    separately so their count can't masquerade as real fixes."""
    prev = (db.query(CrawlRun)
            .filter(CrawlRun.project_id == run.project_id,
                    CrawlRun.id < run.id, CrawlRun.status == "done")
            .order_by(CrawlRun.id.desc()).first())
    empty = {"new": [], "fixed": [], "new_neardup": 0, "fixed_neardup": 0}
    if not prev:
        return empty

    # The diff only ever reads (check_id, url) pairs and the pages' status, so
    # both sides are fetched as distinct SQL rows instead of whole Issue rows:
    # before this, one page view pulled every issue row of both runs into
    # memory and then compared them in Python.
    # Postgres can hand back the url field alone (details ->> 'url'), which is
    # what keeps the scan small. Any other backend (SQLite in tests) has no
    # JSON path operator on a plain JSON column, so it reads the rows and
    # extracts in Python - same answer, slower.
    _pg = getattr(getattr(db, "bind", None), "dialect", None)
    _pg = getattr(_pg, "name", "") == "postgresql"

    def keys(run_id):
        if _pg:
            url_col = func.json_extract_path_text(Issue.details, "url")
            rows = (db.query(Issue.check_id, url_col)
                    .filter(Issue.crawl_run_id == run_id).distinct().all())
            return {(check_id, url or "") for check_id, url in rows}
        rows = (db.query(Issue.check_id, Issue.details)
                .filter(Issue.crawl_run_id == run_id).all())
        return {(check_id, (details or {}).get("url") or "")
                for check_id, details in rows}

    def page_urls(run_id):
        """One scan per run, split here: ok pages and any pages."""
        rows = (db.query(Page.url, Page.status_code)
                .filter(Page.crawl_run_id == run_id).all())
        ok, any_ = set(), set()
        for url, status in rows:
            if not url:
                continue
            any_.add(url)
            if status == 200:
                ok.add(url)
        return ok, any_

    cur, old = keys(run.id), keys(prev.id)
    ok_cur, any_cur = page_urls(run.id)
    ok_old, any_old = page_urls(prev.id)

    def comparable(check_id, url):
        if not url:
            return False
        if check_id in _FETCH_CHECKS:
            return url in any_cur and url in any_old
        return url in ok_cur and url in ok_old

    new = sorted((c, u) for c, u in cur - old if comparable(c, u))
    fixed = sorted((c, u) for c, u in old - cur if comparable(c, u))
    return {
        "new": [x for x in new if x[0] != _NEAR_DUP],
        "fixed": [x for x in fixed if x[0] != _NEAR_DUP],
        "new_neardup": sum(1 for x in new if x[0] == _NEAR_DUP),
        "fixed_neardup": sum(1 for x in fixed if x[0] == _NEAR_DUP),
    }

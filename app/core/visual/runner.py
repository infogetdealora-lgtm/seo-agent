"""The visual pass: render the page in a real browser and measure it.

The crawl itself only ever sees the HTML source, so anything decided by CSS -
a box that overflows, grey-on-grey text, a grid that breaks at 320px - was
invisible to the audit. This pass opens a few pages of the run at the three
widths that matter (desktop, phone, small phone), measures what the browser
actually painted, and turns those measurements into the same Issue rows the
text checks produce, so the report reads them the same way.

It is deliberately optional and never fatal: no Playwright, a page that times
out, a site that blocks the browser - the text audit is untouched and the run
finishes with what it had. A page that could not be rendered produces no
findings, never guessed ones.
"""
import logging
import time

from app.core.visual.checks import SEVERITY_OF, findings
from app.core.visual.measure import MEASURE_JS

log = logging.getLogger(__name__)

# desktop, phone, small phone: the widths the design is judged at
DEFAULT_VIEWPORTS = ((1440, 900), (390, 844), (320, 568))


import threading

# One Chromium at a time in the whole process: on the 512MB instance a second
# browser next to a crawl and the app took it down with an OOM (11:18, 2026-12-05).
_BROWSER_SLOT = threading.Semaphore(1)

# The second wall. The instance was OOM-killed three times on 512MB (Dec 5
# 11:18 instance zpsjp, Dec 6 01:05 instance plzml, Dec 6 01:45 instance vdvd9)
# and each kill threw away the whole audit. Past this much memory the browser
# stops rendering and the audit finishes with what it already measured.
#
# 300, not 400: the 01:45 curve read 386.2MB when the text checks ended, and one
# Chromium page on three viewports pushed the container over 512MB about 13
# seconds later. At 400MB there was nothing left to spend (Fathi, item 81,
# 2026-12-06).
MEM_GUARD_MB = 300.0

# What one Chromium page at three viewports needs next to a parent process
# (item 88). Measured on the 512MB box: the container read 386.2MB when the
# text checks ended and crossed 512MB about 13 seconds after the browser
# launched, so the browser's own share is around 130-160MB. Below the floor the
# phase still runs, on one viewport instead of three: a focus ring measured at
# 390px beats seventeen checks skipped.
VISUAL_NEED_MB = 160.0
VISUAL_MIN_MB = 90.0
SAFETY_MB = 40.0
FALLBACK_LIMIT_MB = 512.0


def visual_room(parent_mb: float | None) -> dict:
    """Can a browser child fit next to this parent, and with what ceiling?

    The child measures the *container* while it runs (Chromium is in the same
    cgroup), so the number it must respect is the container limit minus a
    safety margin - not the 300MB in-process guard, which a parent already
    sitting at 346.8MB would trip the moment the child starts (item 88).
    """
    from app.core import memlog as _mem
    if _mem.guard_cap(MEM_GUARD_MB) is None:
        # a machine with gigabytes free: no arithmetic, no cap
        return {"spawn": True, "guard_mb": MEM_GUARD_MB, "room_mb": None,
                "viewports": "full", "limit_mb": None}
    limit = _mem.limit_mb() or FALLBACK_LIMIT_MB
    guard_mb = max(VISUAL_MIN_MB, float(limit) - SAFETY_MB)
    if parent_mb is None:
        return {"spawn": True, "guard_mb": guard_mb, "room_mb": None,
                "viewports": "full", "limit_mb": limit}
    room = float(limit) - float(parent_mb) - SAFETY_MB
    if room < VISUAL_MIN_MB:
        return {"spawn": False, "guard_mb": guard_mb, "room_mb": round(room, 1),
                "viewports": None, "limit_mb": limit}
    mode = "full" if room >= VISUAL_NEED_MB else "one"
    return {"spawn": True, "guard_mb": guard_mb, "room_mb": round(room, 1),
            "viewports": mode, "limit_mb": limit}


def _rss_over(limit_mb: float) -> tuple[bool, float | None]:
    """Is the container already past the memory guard? (False when unknown.)

    It reads the whole container, not this process: Chromium is a child process
    in the same cgroup, so its memory never showed up in /proc/self/status and
    the first guard was blind to the biggest consumer (Fathi, item 81).
    """
    from app.core import memlog
    mb = memlog.current_mb()
    if mb is None:
        return False, None
    cap = memlog.guard_cap(limit_mb)
    if cap is None:  # a machine with gigabytes free: the 300MB cap is meaningless
        return False, mb
    return mb >= float(cap), mb


# The child gets its own clock, and the parent never waits longer than this for
# it: a stuck browser must cost the visual phase, never the audit.
CHILD_MAX_S = 180.0


def run_visual_isolated(pages, settings=None, max_pages: int = 1,
                        max_seconds: float = 60.0,
                        used: dict | None = None) -> tuple[list[dict], bool]:
    """Run the browser phase in a child process. Returns (issues, measured).

    A fresh interpreter is the only way to give the browser room on a 512MB
    instance: the audit is already at 332.8MB when the text checks end (run 46,
    2026-12-06), so the same process can never hold both. `measured=False` means
    the phase produced nothing and the caller marks the visual checks skipped.
    """
    import json as _json
    import subprocess
    import sys as _sys

    from app.core import memlog as _mem

    payload = {
        "pages": [{"id": getattr(p, "id", None), "url": getattr(p, "url", "")}
                  for p in (pages or [])],
        "viewports": getattr(settings, "visual_viewports", "") or "",
        "timeout_ms": int(getattr(settings, "visual_timeout_ms", 20000) or 20000),
        "max_seconds": float(max_seconds),
        "per_check": int(getattr(settings, "visual_max_per_check", 5) or 5),
        "max_pages": int(max_pages),
    }
    # The parent's memory counts against the same container, but the number to
    # compare is the room left, not the 300MB in-process guard: that guard is
    # about a browser sharing this heap, and this browser has a heap of its own
    # (item 88). Give the freed arenas back first - a crawl that just dropped
    # 999 pages still reads their memory until the libc returns it.
    before = _mem.current_mb()
    after = _mem.trim()
    if after is not None and before is not None and before - after >= 1.0:
        _mem.note("visual trim", f"before={before} after={after}")
        log.info("visual: trimmed %sMB back to the OS before the child (%.1f -> %.1f)",
                 round(before - after, 1), before, after)
    mb = _mem.current_mb()
    room = visual_room(mb)
    if not room["spawn"]:
        _mem.note("visual guard",
                  f"limit={room['limit_mb']} mb={mb} room={room['room_mb']} stage=before-child")
        log.warning("visual child not started: container %sMB of %sMB leaves %sMB, "
                    "under the %sMB a browser needs", mb, room["limit_mb"],
                    room["room_mb"], VISUAL_MIN_MB)
        return [], False
    if room["viewports"] == "one":
        # room for a browser but not for three viewports: measure one
        payload["viewports"] = "390x844"
        _mem.note("visual narrow", f"room={room['room_mb']} viewports=1")
        log.warning("visual: %sMB of room, so one viewport (390x844) instead of three",
                    room["room_mb"])
    payload["guard_mb"] = room["guard_mb"]
    if used is not None:
        # what the browser will really render, for the report to say out loud
        used["viewports"] = payload.get("viewports") or "default"
    timeout = min(CHILD_MAX_S, float(max_seconds) + 60.0)
    try:
        proc = subprocess.run([_sys.executable, "-m", "app.core.visual.worker"],
                              input=_json.dumps(payload), capture_output=True,
                              text=True, timeout=timeout)
    except Exception as exc:  # noqa: BLE001 - a broken child is a skipped phase
        log.warning("visual child could not run: %s", exc)
        return [], False
    lines = [ln for ln in (proc.stdout or "").strip().splitlines() if ln.strip()]
    data = {}
    if lines:
        try:
            data = _json.loads(lines[-1])
        except ValueError:
            data = {}
    if not data.get("ok"):
        log.warning("visual child failed (rc=%s): %s", proc.returncode,
                    (data.get("error") or (proc.stderr or "")[-200:]))
        return [], False
    issues = [i for i in (data.get("issues") or []) if isinstance(i, dict)]
    measured = bool(data.get("measured")) and bool(issues or data.get("measured"))
    _mem.note("visual child done", f"issues={len(issues)} measured={measured}")
    return issues, measured


def viewports(raw: str = "") -> list[tuple[int, int]]:
    """Parse "1440x900,390x844" into pairs; fall back to the default three."""
    out = []
    for part in (raw or "").split(","):
        part = part.strip().lower()
        if "x" not in part:
            continue
        w, _, h = part.partition("x")
        try:
            wi, hi = int(w), int(h)
        except ValueError:
            continue
        if 200 <= wi <= 4000 and 200 <= hi <= 4000:
            out.append((wi, hi))
    return out or list(DEFAULT_VIEWPORTS)


def _pages_to_render(pages, max_pages: int) -> list:
    """The home page first, then the rest in crawl order: the pages a visitor
    lands on are the ones a broken layout hurts most."""
    pages = [p for p in pages if getattr(p, "url", "") and getattr(p, "id", None)]
    home = [p for p in pages if (getattr(p, "url", "") or "").rstrip("/").count("/") <= 2]
    rest = [p for p in pages if p not in home]
    return (home + rest)[:max(0, max_pages)]


def run_visual_audit(pages, settings=None, max_pages: int = 3,
                     max_seconds: float | None = None,
                     snapshot: dict | None = None,
                     guard_mb: float | None = None) -> list[dict] | None:
    """Measure up to max_pages pages at every viewport and return issue dicts.

    A finding is reported once per selector, at the narrowest viewport where it
    appeared, with the viewports it was seen at in its evidence - the same
    defect at 320 and 390 is one defect, not two.
    """
    targets = _pages_to_render(pages or [], max_pages)
    if not targets:
        return []
    # None means "the browser never measured a page": the caller marks the
    # visual checks skipped. An empty list would claim a clean page we never
    # looked at (item 76, Fathi 2026-12-05).

    sizes = viewports(getattr(settings, "visual_viewports", "") or "")
    timeout_ms = int(getattr(settings, "visual_timeout_ms", 20000) or 20000)
    budget_s = float(getattr(settings, "visual_max_seconds", 240) or 240)
    if max_seconds is not None:  # the audit as a whole has a ceiling (2026-12-05)
        budget_s = max(1.0, min(budget_s, float(max_seconds)))
    per_check = int(getattr(settings, "visual_max_per_check", 5) or 5)
    started = time.monotonic()

    seen: dict[tuple, dict] = {}
    order: list[tuple] = []
    if not _BROWSER_SLOT.acquire(blocking=False):
        log.info("visual audit skipped: another browser is already running")
        return None
    try:
        # Before the browser, not before the first page: on run 45 the
        # container read 461MB when the phase began, and `browser.launch()`
        # alone killed the instance — the per-page check never got a chance to
        # run (Fathi, item 81, 2026-12-06).
        _ceiling = float(guard_mb or MEM_GUARD_MB)
        over, mb = _rss_over(_ceiling)
        if over:
            from app.core import memlog as _mem0
            _mem0.note("visual guard",
                       f"guard={_ceiling} mb={mb} stage=before-launch")
            log.warning("visual audit skipped: memory %sMB is already over the "
                        "%sMB guard, so the browser was never launched", mb, _ceiling)
            return None
        try:
            return _render(pages, targets, sizes, timeout_ms, budget_s, per_check,
                           started, seen, order, snapshot, guard_mb=_ceiling)
        except ImportError:      # noqa: BLE001 - optional dependency
            log.info("visual audit skipped: playwright is not installed")
            return None
    finally:
        _BROWSER_SLOT.release()


def _render(pages, targets, sizes, timeout_ms, budget_s, per_check, started,
            seen, order, snapshot=None, guard_mb: float | None = None):
    guard_mb = float(guard_mb or MEM_GUARD_MB)
    # Imported here so a test can drive the render loop without Playwright and
    # so a missing browser is a skipped phase, never a broken audit.
    from playwright.sync_api import sync_playwright
    from app.core import memlog as _mem
    # Say the parallelism out loud instead of leaving it to be guessed: one
    # browser, one context, one page at a time (Fathi, item 80, 2026-12-06).
    _mem.note("visual run", f"pages={len(targets)} viewports={len(sizes)} concurrency=1")
    log.info("visual audit: %s page(s) x %s viewport(s), 1 browser, 1 page at a time",
             len(targets), len(sizes))
    try:
        with sync_playwright() as pw:
            browser = pw.chromium.launch(args=["--no-sandbox", "--disable-dev-shm-usage",
                                               "--disable-gpu", "--disable-extensions",
                                               "--js-flags=--max-old-space-size=128"])
            try:
                tripped = False
                for width, height in sizes:
                    if time.monotonic() - started > budget_s:
                        log.info("visual audit budget reached at %sx%s", width, height)
                        break
                    ctx = browser.new_context(
                        viewport={"width": width, "height": height},
                        device_scale_factor=1)
                    try:
                        page = ctx.new_page()
                        page.set_default_timeout(timeout_ms)
                        for target in targets:
                            if time.monotonic() - started > budget_s:
                                break
                            over, mb = _rss_over(guard_mb)
                            if over:
                                _mem.note("visual guard",
                                          f"guard={guard_mb} mb={mb} "
                                          f"rendered={snapshot.get('pages', 0) if snapshot else 0}")
                                log.warning("visual audit stopped: memory %sMB is over the "
                                            "%sMB guard; keeping what was measured", mb, guard_mb)
                                tripped = True
                                break
                            url = getattr(target, "url", "")
                            try:
                                page.goto(url, wait_until="load", timeout=timeout_ms)
                                # settle lazy images so the layout measured is
                                # the one a visitor sees, not the pre-scroll one
                                page.evaluate("() => window.scrollTo(0, document.body.scrollHeight)")
                                page.wait_for_timeout(120)
                                page.evaluate("() => window.scrollTo(0, 0)")
                                page.wait_for_timeout(120)
                                measured = page.evaluate(MEASURE_JS)
                            except Exception as exc:      # noqa: BLE001
                                log.info("visual audit could not render %s: %s", url, exc)
                                continue
                            _collect(measured, target, width, height, per_check,
                                     seen, order)
                            # One rendered page measures every visual check, so
                            # a phase cut short still has real results: hand
                            # them over now instead of losing all 17 (item 76).
                            if snapshot is not None:
                                snapshot["pages"] = snapshot.get("pages", 0) + 1
                                snapshot["issues"] = _as_issues(seen, order)
                    finally:
                        ctx.close()
                    if tripped:
                        break
            finally:
                browser.close()
                _mem.note("visual closed", f"rendered={snapshot.get('pages', 0) if snapshot else 0}")
    except Exception as exc:      # noqa: BLE001 - a browser failure never fails the audit
        log.info("visual audit stopped: %s", exc)
        return _as_issues(seen, order)

    return _as_issues(seen, order)


def _collect(measured: dict, target, width: int, height: int, per_check: int,
             seen: dict, order: list) -> None:
    if not isinstance(measured, dict):
        return
    per_check_counts: dict[str, int] = {}
    for f in findings(measured):
        cid = f.get("check_id")
        if cid not in SEVERITY_OF:
            continue
        key = (getattr(target, "id", None), cid, f.get("selector"))
        vp = f"{width}x{height}"
        if key in seen:
            if vp not in seen[key]["details"]["viewports"]:
                seen[key]["details"]["viewports"].append(vp)
            continue
        n = per_check_counts.get(cid, 0)
        if n >= per_check:
            continue        # one check must not flood a page
        per_check_counts[cid] = n + 1
        seen[key] = {
            "page_id": getattr(target, "id", None),
            "check_id": cid,
            "severity": f.get("severity") or SEVERITY_OF[cid],
            "details": {
                "url": getattr(target, "url", ""),
                "viewport": vp,
                "viewports": [vp],
                "selector": f.get("selector") or "",
                "value": f.get("value") or "",
                "threshold": f.get("threshold") or "",
                **(f.get("extra") or {}),
            },
        }
        order.append(key)


def _as_issues(seen: dict, order: list) -> list[dict]:
    return [seen[k] for k in order if k in seen]

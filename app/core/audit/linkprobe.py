"""Gentle probing of internal link targets the crawl itself never fetched
(Sherif's spec for the weekly link checks):
- fixed spacing between requests (default 6s, never below 5s);
- Retry-After honored on 429 (capped at 60s), one retry per hop;
- 429/5xx/transport errors are "unverified", NEVER a 404 verdict;
- redirects followed hop by hop so the landing URL can serve as reference;
- canonical link extracted on 200 when asked (reference for slug compare).
"""
import re
import time
from urllib.parse import urljoin

import httpx

USER_AGENT = "SEOAgentBot/0.2 (+https://seo-agent.local; respectful link checker)"
MAX_HOPS = 5
RETRY_AFTER_CAP = 60.0


def _retry_after_seconds(resp) -> float | None:
    raw = resp.headers.get("retry-after")
    if not raw:
        return None
    try:
        return min(float(raw), RETRY_AFTER_CAP)
    except ValueError:
        pass
    try:
        from email.utils import parsedate_to_datetime
        import datetime as _dt
        when = parsedate_to_datetime(raw)
        return max(0.0, min((when - _dt.datetime.now(_dt.timezone.utc)).total_seconds(),
                            RETRY_AFTER_CAP))
    except (TypeError, ValueError):
        return None


def probe_targets(urls, interval: float = 6.0, max_targets: int = 300,
                  want_canonical: bool = False, rotate_key=None,
                  heartbeat=None, max_seconds: float = 1800.0, progress=None,
                  per_target_s: float = 30.0) -> dict:
    """Probe each URL gently. Order is deterministic but ROTATES with
    rotate_key (the crawl run id — Kareem note 3): a capped run probes a
    different sample each week instead of the same fixed prefix, so every
    target gets verified over successive runs.

    Returns {url: {"status": int|None, "final_url": str|None,
                   "canonical": str|None, "unverified": bool}}.
    When max_targets truncates the list, results["__skipped__"] = n."""
    interval = max(5.0, float(interval or 6.0))
    uniq = set(urls)
    if rotate_key is not None:
        import hashlib
        targets = sorted(uniq, key=lambda u: hashlib.sha1(
            f"{rotate_key}|{u}".encode()).hexdigest())
    else:
        targets = sorted(uniq)
    skipped = 0
    if max_targets and len(targets) > max_targets:
        skipped = len(targets) - max_targets
        targets = targets[:max_targets]
    from app.core.netguard import safe_url
    results: dict = {}
    last = [0.0]

    def space():
        wait = interval - (time.monotonic() - last[0])
        if wait > 0:
            time.sleep(wait)
        last[0] = time.monotonic()

    t_start = time.monotonic()
    if progress is not None:
        progress(0, len(targets))
    from concurrent.futures import ThreadPoolExecutor, TimeoutError as _FTimeout

    def _probe_one(client, url):
        """One target, end to end. Runs on its own thread so the pass can walk
        away from it: httpx's timeout is per socket operation, and a server
        that trickles a byte every few seconds keeps resetting it (measured on
        run 55, 2026-12-10: one target held the pass for six minutes)."""
        entry = {"status": None, "final_url": None, "canonical": None,
                 "unverified": False}
        current, hops = url, 0
        t_target = time.monotonic()
        while hops <= MAX_HOPS:
            hops += 1
            # One target must never own the pass. Measured on run 55
            # (2026-12-10): the pass sat on a single target for four
            # minutes (5 of 20 done) because every hop pays the spacing,
            # the 15s request timeout and up to 60s of Retry-After, and
            # MAX_HOPS multiplies all three. Past its own ceiling the
            # target is unverified - re-checked next run, never a 404.
            if per_target_s and (time.monotonic() - t_target) > per_target_s:
                entry["unverified"] = True
                break
            # SSRF guard: re-validate every hop; an unsafe redirect
            # target is unverified (re-checked later), never a 404.
            if not safe_url(current):
                entry["unverified"] = True
                break
            space()
            try:
                resp = client.get(current, follow_redirects=False)
            except Exception:
                entry["unverified"] = True
                break
            if resp.status_code == 429:
                # Sherif: respect Retry-After, then ONE retry; a persistent
                # 429 is unverified, never a broken-link verdict.
                ra = _retry_after_seconds(resp)
                time.sleep(ra if ra is not None else interval * 2)
                space()
                try:
                    resp = client.get(current, follow_redirects=False)
                except Exception:
                    entry["unverified"] = True
                    break
                if resp.status_code == 429 or resp.status_code >= 500:
                    entry["unverified"] = True
                    break
            if resp.status_code >= 500:
                entry["unverified"] = True
                break
            entry["status"] = resp.status_code
            if 300 <= resp.status_code < 400:
                loc = resp.headers.get("location")
                if not loc:
                    break
                current = urljoin(current, loc)
                continue
            entry["final_url"] = current
            if resp.status_code == 200 and want_canonical:
                m = re.search(r"<link[^>]+rel=[\"']canonical[\"'][^>]*>",
                              resp.text[:200000], re.I)
                if m:
                    hm = re.search(r"href=[\"']([^\"']+)", m.group(0), re.I)
                    if hm:
                        entry["canonical"] = urljoin(current, hm.group(1))
            break
        return entry

    with httpx.Client(timeout=15, headers={"User-Agent": USER_AGENT}) as client:
        pool = ThreadPoolExecutor(max_workers=1)
        hard_cap = max(1.0, float(per_target_s or 30))
        for idx, url in enumerate(targets):
            # Total budget (Kareem): a probe pass must end; anything left is
            # reported skipped and re-checked next run.
            if max_seconds and (time.monotonic() - t_start) > max_seconds:
                skipped += len(targets) - idx
                break
            try:
                entry = pool.submit(_probe_one, client, url).result(timeout=hard_cap)
            except _FTimeout:
                # The worker is still inside that request. Abandon it with its
                # thread and carry on: a slow target is unverified, never a 404.
                pool.shutdown(wait=False, cancel_futures=True)
                pool = ThreadPoolExecutor(max_workers=1)
                entry = {"status": None, "final_url": None, "canonical": None,
                         "unverified": True}
            results[url] = entry
            if heartbeat is not None:
                heartbeat()
            if progress is not None:
                progress(idx + 1, len(targets))
        pool.shutdown(wait=False, cancel_futures=True)
    if skipped:
        results["__skipped__"] = skipped
    return results

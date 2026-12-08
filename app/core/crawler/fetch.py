"""HTTP fetching with rate limiting + redirect-chain capture.
JS rendering (Playwright) is optional and only attempted when static HTML
looks empty; imported lazily so the app runs without Playwright installed."""
import threading
import time
import httpx

USER_AGENT = "SEOAgentBot/0.1 (+https://seo-agent.local; respectful crawler)"

_last_hit: list[float] = [0.0]
_throttle_lock = threading.Lock()
# Adaptive slowdown shared by all workers: 429s push the spacing up,
# successful responses let it decay back toward 1x.
_penalty: list[float] = [1.0]


def _penalize():
    with _throttle_lock:
        _penalty[0] = min(_penalty[0] * 2.0, 8.0)


def _reward():
    with _throttle_lock:
        _penalty[0] = max(1.0, _penalty[0] * 0.7)


def _retry_after_seconds(resp: httpx.Response) -> float | None:
    raw = resp.headers.get("retry-after")
    if not raw:
        return None
    try:
        return min(float(raw), 60.0)
    except ValueError:
        pass
    try:
        from email.utils import parsedate_to_datetime
        import datetime as _dt
        when = parsedate_to_datetime(raw)
        return max(0.0, min((when - _dt.datetime.now(_dt.timezone.utc)).total_seconds(), 60.0))
    except (TypeError, ValueError):
        return None


def _throttle(rps: float):
    """Global rate limit, thread-safe: spaces requests >= 1/rps apart across
    all concurrent crawler workers."""
    if rps <= 0:
        return
    with _throttle_lock:
        now = time.monotonic()
        wait = (_penalty[0] / rps) - (now - _last_hit[0])
        if wait > 0:
            _last_hit[0] = now + wait
        else:
            _last_hit[0] = now
    if wait > 0:
        time.sleep(wait)


def fetch(client: httpx.Client, url: str, rps: float = 2.0,
          max_redirects: int = 5, timeout: float | None = None) -> dict:
    """Returns {final_url, status, html, load_ms, redirect_chain, error}.

    `timeout` (seconds) overrides the client default for this one request: the
    crawl passes the time left in its budget, so a fetch that starts near the
    deadline cannot run 12 more seconds past it (item 68)."""
    from app.core.netguard import safe_url
    # NB: no _throttle() here — every hop inside the loop below throttles, and
    # the extra call made each request pay the rate gate twice (one request
    # every 1/rps became one every 2/rps).
    chain = []
    current = url
    start = time.monotonic()
    try:
        _attempt = 0
        _hop = 0
        while _hop <= max_redirects:
            _hop += 1
            # SSRF guard (Kareem): re-validate EVERY hop — a redirect can
            # point at a private/internal address.
            if not safe_url(current):
                return {"final_url": current, "status": None, "html": "",
                        "load_ms": 0, "redirect_chain": chain,
                        "error": "unsafe_url"}
            _throttle(rps)
            # The clock starts after the rate gate: load_ms is how long the
            # server took, not how long the crawler waited its turn. A paced
            # scan (one request every 15 s) reported 15 s of "server time" on
            # every page, and the slow_ttfb check flagged the whole site
            # (measured on a real scan, 2026-12-08).
            start = time.monotonic()
            _kw = {"follow_redirects": False,
                   "headers": {"User-Agent": USER_AGENT}}
            if timeout is not None:
                _kw["timeout"] = timeout
            resp = client.get(current, **_kw)
            chain.append({"url": current, "status": resp.status_code})
            if resp.status_code == 429 and _attempt < 3:
                # Rate-limited (shared hosts like Hostinger do this fast):
                # slow everyone down, wait Retry-After or exponential backoff,
                # then retry the same hop without consuming a redirect hop.
                _penalize()
                _attempt += 1
                time.sleep(_retry_after_seconds(resp) or min(2.0 * (2 ** _attempt), 20.0))
                chain.pop()
                _hop -= 1  # a 429 retry is not a redirect hop
                continue
            if resp.is_redirect and "location" in resp.headers:
                current = httpx.URL(current).join(resp.headers["location"])
                current = str(current)
                continue
            _last_hit[0] = time.monotonic()
            if resp.status_code != 429:
                _reward()
            ctype = resp.headers.get("content-type", "")
            binary = any(t in ctype for t in ("image/", "video/", "audio/",
                         "octet-stream", "application/pdf", "font/"))
            html = "" if binary else resp.text
            # A 30MB page kept per worker is how a 512MB instance dies: the
            # HTML only feeds the checks, and the first two megabytes carry
            # the head and every link a scan needs (2026-12-05).
            try:
                from app.config import get_settings
                cap = int(getattr(get_settings(), "crawl_max_html_bytes", 2_000_000) or 0)
            except Exception:  # noqa: BLE001
                cap = 2_000_000
            if cap and len(html) > cap:
                html = html[:cap]
            return {"final_url": current, "status": resp.status_code, "html": html,
                    "load_ms": int((time.monotonic() - start) * 1000),
                    "redirect_chain": chain, "error": None}
    except httpx.HTTPError as e:
        return {"final_url": current, "status": None, "html": "", "load_ms": 0,
                "redirect_chain": chain, "error": str(e)}
    return {"final_url": current, "status": None, "html": "", "load_ms": 0,
            "redirect_chain": chain, "error": "too many redirects"}


def visible_text(html: str) -> str:
    """The text of the page as delivered, tags and scripts stripped."""
    import re
    body = re.search(r"<body[^>]*>(.*?)</body>", html or "", re.S | re.I)
    raw = body.group(1) if body else (html or "")
    raw = re.sub(r"<(script|style|noscript)[^>]*>.*?</\1>", " ", raw, flags=re.S | re.I)
    return re.sub(r"<[^>]+>", " ", raw)


def looks_empty(html: str) -> bool:
    return len(visible_text(html).strip()) < 50


def raw_word_count(html: str) -> int:
    """Words in the HTML as served, before any rendering (R49)."""
    return len(visible_text(html).split())


# Chromium is memory-hungry: a render slot keeps the pool from launching one
# browser per worker on a JS-heavy site (the 512MB instance died that way).
_render_slots = threading.BoundedSemaphore(2)


def render_with_playwright(url: str, timeout_ms: int = 15000) -> str | None:
    """Optional JS rendering. Returns rendered HTML or None if unavailable."""
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        return None
    if not _render_slots.acquire(timeout=timeout_ms / 1000 + 5):
        return None
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(args=["--no-sandbox", "--disable-dev-shm-usage"])
            page = browser.new_page(user_agent=USER_AGENT)
            page.goto(url, timeout=timeout_ms, wait_until="networkidle")
            html = page.content()
            # Item 90: close the page, not only the browser, and hand the heap
            # back after a render - a JS page is the heaviest thing this worker
            # touches, and 1000 of them in a row is what the 370MB was made of.
            try:
                page.close()
            except Exception:  # noqa: BLE001
                pass
            browser.close()
            try:
                from app.core import memlog as _mem_r
                _mem_r.note("render done", f"url={url[:80]} mb={_mem_r.current_mb()}")
            except Exception:  # noqa: BLE001
                pass
            return html
    except Exception:
        return None
    finally:
        _render_slots.release()

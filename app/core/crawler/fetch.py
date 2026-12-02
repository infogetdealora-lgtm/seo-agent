"""HTTP fetching with rate limiting + redirect-chain capture.
JS rendering (Playwright) is optional and only attempted when static HTML
looks empty; imported lazily so the app runs without Playwright installed."""
import threading
import time
import httpx

USER_AGENT = "SEOAgentBot/0.1 (+https://seo-agent.local; respectful crawler)"

_last_hit: list[float] = [0.0]
_throttle_lock = threading.Lock()


def _throttle(rps: float):
    """Global rate limit, thread-safe: spaces requests >= 1/rps apart across
    all concurrent crawler workers."""
    if rps <= 0:
        return
    with _throttle_lock:
        now = time.monotonic()
        wait = (1.0 / rps) - (now - _last_hit[0])
        if wait > 0:
            _last_hit[0] = now + wait
        else:
            _last_hit[0] = now
    if wait > 0:
        time.sleep(wait)


def fetch(client: httpx.Client, url: str, rps: float = 2.0,
          max_redirects: int = 5) -> dict:
    """Returns {final_url, status, html, load_ms, redirect_chain, error}."""
    _throttle(rps)
    chain = []
    current = url
    start = time.monotonic()
    try:
        for _hop in range(max_redirects + 1):
            _throttle(rps)
            resp = client.get(current, follow_redirects=False,
                              headers={"User-Agent": USER_AGENT})
            chain.append({"url": current, "status": resp.status_code})
            if resp.is_redirect and "location" in resp.headers:
                current = httpx.URL(current).join(resp.headers["location"])
                current = str(current)
                continue
            _last_hit[0] = time.monotonic()
            ctype = resp.headers.get("content-type", "")
            binary = any(t in ctype for t in ("image/", "video/", "audio/",
                         "octet-stream", "application/pdf", "font/"))
            html = "" if binary else resp.text
            return {"final_url": current, "status": resp.status_code, "html": html,
                    "load_ms": int((time.monotonic() - start) * 1000),
                    "redirect_chain": chain, "error": None}
    except httpx.HTTPError as e:
        return {"final_url": current, "status": None, "html": "", "load_ms": 0,
                "redirect_chain": chain, "error": str(e)}
    return {"final_url": current, "status": None, "html": "", "load_ms": 0,
            "redirect_chain": chain, "error": "too many redirects"}


def looks_empty(html: str) -> bool:
    import re
    body = re.search(r"<body[^>]*>(.*?)</body>", html, re.S | re.I)
    text = re.sub(r"<[^>]+>", "", body.group(1) if body else html).strip()
    return len(text) < 50


def render_with_playwright(url: str, timeout_ms: int = 15000) -> str | None:
    """Optional JS rendering. Returns rendered HTML or None if unavailable."""
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        return None
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(args=["--no-sandbox", "--disable-dev-shm-usage"])
            page = browser.new_page(user_agent=USER_AGENT)
            page.goto(url, timeout=timeout_ms, wait_until="networkidle")
            html = page.content()
            browser.close()
            return html
    except Exception:
        return None

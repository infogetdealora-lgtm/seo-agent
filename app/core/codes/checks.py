"""The four checks. Each one returns plain data; verdicts are decided here so
the weekly runner and the report never re-interpret a status code.

Rules that keep the audit honest:
- a 403/429 from a store is a bot wall, not a broken link;
- a 5xx anywhere is a transient error, never an alert (retried next week);
- a code that exists only in an attribute, an image alt, a script string or a
  hidden node is NOT "published as text" - AI crawlers and search engines
  cannot read it;
- the /go/ hop is not followed into the store, so a store's bot protection
  can never look like a defect on our side.
"""
from urllib.parse import urlparse

import httpx
from selectolax.lexbor import LexborHTMLParser as HTMLParser

from ..crawler.fetch import USER_AGENT
from ..netguard import safe_url

TIMEOUT_S = 15.0
TEXT_SELECTORS = (".cphub-crow-code-text", ".ctk-pcard__code b",
                  ".cphub-coupon-card__code-text", ".ctk-slide-code__a")


def make_client():
    return httpx.Client(timeout=TIMEOUT_S, follow_redirects=False,
                        headers={"User-Agent": USER_AGENT})


def meta_noindex(html: str) -> bool:
    """True when the page itself asks not to be indexed."""
    if not html:
        return False
    tree = HTMLParser(html)
    node = tree.css_first('meta[name="robots"], meta[name="googlebot"]')
    if node is None:
        return False
    return "noindex" in ((node.attributes or {}).get("content", "") or "").lower()


def fetch_page(client, url: str) -> dict:
    """{status, html, error}. Follows up to 3 hops, guarded on every hop."""
    current = url
    for _ in range(4):
        if not safe_url(current):
            return {"status": None, "html": "", "error": "unsafe_url",
                    "final_url": current}
        try:
            resp = client.get(current, follow_redirects=False)
        except httpx.HTTPError as e:
            return {"status": None, "html": "", "error": type(e).__name__,
                    "final_url": current}
        if resp.is_redirect and "location" in resp.headers:
            current = str(httpx.URL(current).join(resp.headers["location"]))
            continue
        ctype = resp.headers.get("content-type", "")
        binary = any(t in ctype for t in ("image/", "video/", "audio/",
                                          "octet-stream", "application/pdf"))
        html = "" if binary else resp.text
        return {"status": resp.status_code, "html": html, "error": None,
                "final_url": current}
    return {"status": None, "html": "", "error": "too_many_redirects",
            "final_url": current}


def page_verdict(result: dict, rows_found: int, canonical: str = "",
                 noindex: bool = False) -> str:
    """ok | missing | soft404 | error"""
    status = result.get("status")
    if status is None:
        return "error"
    if status in (404, 410):
        return "missing"
    if status >= 500:
        return "error"
    if status >= 400:
        return "error"          # 403/429: bot wall or throttling, not a defect
    if noindex or rows_found == 0:
        return "soft404"        # a 200 with no coupon rows is a dead page
    return "ok"


def _hidden(node) -> bool:
    cur = node
    while cur is not None:
        style = ((cur.attributes or {}).get("style") or "").replace(" ", "").lower()
        if "display:none" in style or "visibility:hidden" in style:
            return True
        if (cur.attributes or {}).get("hidden") is not None:
            return True
        cur = cur.parent
    return False


def code_is_text(html: str, code: str) -> bool:
    """True only when the code is literal, visible, server-rendered text."""
    norm = (code or "").strip().upper()
    if not norm or not html:
        return False
    tree = HTMLParser(html)
    for sel in TEXT_SELECTORS:
        for node in tree.css(sel):
            if (node.text(strip=True) or "").strip().upper() == norm and not _hidden(node):
                return True
    for bad in tree.css("script, style, noscript, template, [hidden]"):
        bad.decompose()
    for node in tree.css("[style]"):
        st = ((node.attributes or {}).get("style") or "").replace(" ", "").lower()
        if "display:none" in st or "visibility:hidden" in st:
            node.decompose()
    body = tree.body
    if body is None:
        return False
    text = (body.text(separator=" ", strip=True) or "").upper()
    return norm in text


def check_link(client, go_url: str, own_hosts: set[str],
               expected_host: str = "") -> dict:
    """{ok, status, host, verdict}.

    verdict: ok | no_redirect | self_host | wrong_host | broken | error
    """
    if not go_url:
        return {"ok": False, "status": None, "host": "", "verdict": "broken"}
    if not safe_url(go_url):
        return {"ok": False, "status": None, "host": "", "verdict": "error"}
    try:
        resp = client.get(go_url, follow_redirects=False)
    except httpx.HTTPError as e:
        return {"ok": False, "status": None, "host": "",
                "verdict": "error", "detail": type(e).__name__}
    status = resp.status_code
    if status in (404, 410):
        return {"ok": False, "status": status, "host": "", "verdict": "broken"}
    if status >= 400:
        return {"ok": False, "status": status, "host": "", "verdict": "error"}
    if not (resp.is_redirect and resp.headers.get("location")):
        return {"ok": False, "status": status, "host": "", "verdict": "no_redirect"}
    location = str(httpx.URL(go_url).join(resp.headers["location"]))
    host = (urlparse(location).hostname or "").lower()
    if not host:
        return {"ok": False, "status": status, "host": "", "verdict": "broken"}
    if host in own_hosts:
        return {"ok": False, "status": status, "host": host, "verdict": "self_host"}
    if expected_host and host != expected_host:
        return {"ok": False, "status": status, "host": host, "verdict": "wrong_host"}
    return {"ok": True, "status": status, "host": host, "verdict": "ok"}


def check_store(client, host: str) -> dict:
    """One liveness probe per store per run: is the landing host alive at all?
    403/429 is accepted (bot wall); 404/DNS/TLS means the link lands nowhere."""
    if not host:
        return {"ok": False, "status": None, "verdict": "error"}
    url = f"https://{host}/"
    if not safe_url(url):
        return {"ok": False, "status": None, "verdict": "error"}
    try:
        resp = client.get(url, follow_redirects=True)
    except httpx.HTTPError as e:
        return {"ok": False, "status": None, "verdict": "error",
                "detail": type(e).__name__}
    if resp.status_code in (403, 429) or resp.status_code < 400:
        return {"ok": True, "status": resp.status_code, "verdict": "ok"}
    return {"ok": False, "status": resp.status_code, "verdict": "broken"}

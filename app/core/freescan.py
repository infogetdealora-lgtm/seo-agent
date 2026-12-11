"""Public, no-signup site scan (landing page free tool).

A visitor enters a URL on the landing page and gets a limited audit:
homepage plus a few discovered internal pages, capped and rate-limited per
IP. Results live in the free_scans table as JSON (no Project/User rows).
"""
import datetime as dt
import secrets
import threading
from types import SimpleNamespace as NS
from urllib.parse import urlparse

import httpx
from sqlalchemy.orm import Session

from app.db.models import FreeScan
from app.core.audit.base import Ctx, REGISTRY
from app.core.audit import checks  # noqa: F401  (registers everything)
from app.core.reports.report import health_score, SEVERITY_ORDER
from .crawler.detect import detect_platform
from .crawler.extract import extract_page, same_host, normalize_url, is_excluded_path
from .crawler.fetch import fetch, USER_AGENT
from .crawler.robots import parse_robots, robots_url

FREE_SCAN_PAGES = 5            # homepage + up to 4 internal links
FREE_SCAN_PER_IP_PER_DAY = 3   # rate limit
FREE_SCAN_TIMEOUT_S = 20

_lock = threading.Lock()  # serialize scans on the single free-tier worker


def client_ip(request) -> str:
    # Behind Cloudflare (in front of Render) CF-Connecting-IP is set by Cloudflare
    # itself and replaces any client-sent value, so it is the real client address.
    cf = (request.headers.get("cf-connecting-ip") or "").strip()
    if cf:
        return cf[:64]
    # Fallback: the trusted proxy (Render) APPENDS the real peer to X-Forwarded-For, so the
    # LAST value is the one a client cannot forge; the first is client-supplied.
    fwd = request.headers.get("x-forwarded-for", "")
    if fwd:
        parts = [x.strip() for x in fwd.split(",") if x.strip()]
        if parts:
            return parts[-1][:64]
    return (request.client.host if request.client else "")[:64]


def normalize_target(raw: str) -> str | None:
    """Return a normalized http(s) URL, or None when unusable."""
    raw = (raw or "").strip()
    if not raw:
        return None
    if "://" not in raw:
        raw = "https://" + raw
    p = urlparse(raw)
    if p.scheme not in ("http", "https") or not p.hostname:
        return None
    host = p.hostname.lower()
    # SSRF guard: the shared netguard.safe_url (also used by the crawler,
    # linkprobe and project create/edit) refuses local/private targets.
    from app.core.netguard import safe_url
    if not safe_url(raw):
        return None
    netloc = host if p.port in (None, 80, 443) else f"{host}:{p.port}"
    path = p.path or "/"
    return f"{p.scheme}://{netloc}{path}"


def ip_hit_limit(db: Session, ip: str) -> bool:
    if not ip:
        return False
    since = dt.datetime.utcnow() - dt.timedelta(hours=24)
    n = (db.query(FreeScan)
         .filter(FreeScan.ip == ip, FreeScan.created_at >= since).count())
    return n >= FREE_SCAN_PER_IP_PER_DAY


def start_scan(db: Session, url: str, ip: str) -> FreeScan:
    scan = FreeScan(token=secrets.token_urlsafe(16), url=url, ip=ip,
                    status="running")
    db.add(scan)
    db.commit()
    return scan


from app.core.errors import safe_error


def run_scan(db: Session, scan_id: int) -> None:
    """Background worker: crawl a handful of pages, audit, store JSON."""
    scan = db.get(FreeScan, scan_id)
    if not scan:
        return
    with _lock:
        try:
            _do_scan(db, scan)
        except Exception as e:  # never lose the scan
            scan.status = "failed"
            scan.error = safe_error(e, "free scan")
        scan.finished_at = dt.datetime.utcnow()
        db.commit()


def _do_scan(db: Session, scan: FreeScan) -> None:
    base = scan.url.rstrip("/")
    origin = f"{urlparse(base).scheme}://{urlparse(base).netloc}"
    pages: list[NS] = []
    rows: list[dict] = []
    with httpx.Client(timeout=FREE_SCAN_TIMEOUT_S) as client:
        rp = parse_robots("", origin)
        r0 = fetch(client, robots_url(origin), 2.0)
        if r0["status"] == 200:
            rp = parse_robots(r0["html"], origin)
        seen: set[str] = set()
        queue: list[str] = [base]
        first_html = ""
        while queue and len(seen) < FREE_SCAN_PAGES:
            url = normalize_url(queue.pop(0))
            if not urlparse(url).path:
                url += "/"  # root with and without slash is ONE page (was scored as a duplicate)
            if url in seen or not same_host(url, origin) or is_excluded_path(url):
                continue
            seen.add(url)
            if not rp.can_fetch(USER_AGENT, url):
                continue
            res = fetch(client, url, 2.0)
            if res["status"] != 200 or not res["html"]:
                rows.append({"url": url, "status_code": res["status"] or 0,
                             "title": None, "word_count": 0,
                             "load_ms": res["load_ms"]})
                continue
            if not first_html:
                first_html = res["html"]
            d = extract_page(res["html"], res["final_url"], origin)
            pages.append(NS(
                id=None, url=url, final_url=res["final_url"], status_code=200,
                title=d["title"], meta_description=d["meta_description"],
                h1=d["h1"], h1_count=d["h1_count"], canonical=d["canonical"],
                robots_meta=d["robots_meta"], word_count=d["word_count"],
                lang=d["lang"], load_ms=res["load_ms"],
                schema_json={"items": d["schema_json"], "valid": d["schema_valid"],
                             "error": d.get("schema_error", ""),
                             "hreflangs": d["hreflangs"],
                             "mixed_content": d["mixed_content"]},
                internal_links=d["internal_links"],
                images_without_alt=d["images_without_alt"],
                content_hash=d["content_hash"], shingles=d["shingles"],
                from_sitemap=False, redirect_chain=res["redirect_chain"],
                js_rendered=False,
                extras=d.get("extras")))
            rows.append({"url": url, "status_code": 200, "title": d["title"],
                         "word_count": d["word_count"], "load_ms": res["load_ms"]})
            for link in d["internal_links"]:
                nl = normalize_url(link)
                if nl not in seen and nl not in queue:
                    queue.append(nl)
        scan.platform = detect_platform(origin, client=client,
                                        homepage_html=first_html or None)
    if not pages:
        scan.status = "failed"
        scan.error = "unreachable"
        return
    # A free scan must finish in well under a minute: cap the gentle link probe
    # (5s spacing, 300 targets = up to 30 min otherwise, while holding the lock).
    lite = NS(link_probe_max=4, link_probe_interval=5.0, link_probe_max_seconds=22)
    # A free scan is a five-page sample by definition, so the site-wide checks
    # must say «cannot tell» about an about/contact page it never fetched
    # instead of asserting the site has none (measured 2026-12-12: the free
    # scan of /store/هواوي-مصر/ reported both as missing while both answer 200).
    ctx = Ctx(pages=pages, all_pages=pages, base_url=origin, settings=lite,
              partial_crawl=True)
    issues: list[dict] = []
    by_sev = {s: 0 for s in SEVERITY_ORDER}
    for check in REGISTRY.values():
        for issue in check.issues(ctx):
            if issue["check_id"] == "link_unverified":
                continue  # the free scan probes only a few links; "unverified" would be noise
            if issue["check_id"] == "js_render_unknown":
                continue  # the free scan never renders, so it cannot judge R49
            issues.append({"check_id": issue["check_id"],
                           "severity": issue["severity"],
                           "details": issue.get("details") or {}})
            by_sev[issue["severity"]] = by_sev.get(issue["severity"], 0) + 1
    scan.issues = issues
    scan.pages = rows
    scan.pages_count = len(rows)
    scan.score = health_score(by_sev, scan.pages_count)
    scan.status = "done"
    db.commit()

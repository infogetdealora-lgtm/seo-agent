"""Item 11: collect the facts the seven checks judge, without guessing.

Everything here is read-only except nothing: the writes live in the route that
applies a fix. Each collector returns what it saw, and a failure to read is
reported as None (the check then says it could not judge) rather than as a
passing fact.
"""
from __future__ import annotations

import httpx

from app.core.gsc import fixer, google as g

TIMEOUT = 15.0


def _host(property_url: str) -> str:
    from urllib.parse import urlsplit
    url = property_url if "://" in property_url else f"https://{property_url}"
    return (urlsplit(url).hostname or "").lower()


def probe_schemes(property_url: str, client: httpx.Client | None = None) -> dict | None:
    """What http, https and the www form do, following redirects."""
    host = _host(property_url)
    if not host:
        return None
    apex = host[4:] if host.startswith("www.") else host
    out: dict = {}
    owns = client is None
    c = client or httpx.Client(timeout=TIMEOUT, follow_redirects=True)
    try:
        for key, url in (("https", f"https://{apex}/"), ("http", f"http://{apex}/"),
                         ("www", f"https://www.{apex}/")):
            try:
                r = c.get(url)
            except httpx.HTTPError:
                out[key] = {"status": None}
                continue
            final = str(r.url)
            out[key] = {
                "status": r.status_code,
                "final_url": final,
                "redirects_to_https": final.startswith("https://"),
                "same_host_after_redirect": _host(final) == apex,
            }
    finally:
        if owns:
            c.close()
    return out


def read_robots(property_url: str, client: httpx.Client | None = None) -> dict | None:
    """robots.txt as the crawler sees it: status, a full block, the sitemap lines."""
    host = _host(property_url)
    if not host:
        return None
    apex = host[4:] if host.startswith("www.") else host
    owns = client is None
    c = client or httpx.Client(timeout=TIMEOUT, follow_redirects=True)
    try:
        try:
            r = c.get(f"https://{apex}/robots.txt")
        except httpx.HTTPError:
            return {"status": None, "blocks_all": False, "sitemaps": []}
    finally:
        if owns:
            c.close()
    body = r.text if r.status_code == 200 else ""
    sitemaps, blocks_all = [], False
    for line in body.splitlines():
        clean = line.split("#", 1)[0].strip()
        low = clean.lower()
        if low.startswith("sitemap:"):
            value = clean.split(":", 1)[1].strip()
            if value:
                sitemaps.append(value)
        elif low.replace(" ", "") in ("disallow:/", "disallow:/*"):
            blocks_all = True
    return {"status": r.status_code, "blocks_all": blocks_all, "sitemaps": sitemaps}


def read_sitemaps(conn, access_token: str | None) -> list | None:
    """Search Console's sitemap list, or None when the grant cannot read it."""
    if not access_token:
        return None
    try:
        return g.list_sitemaps(access_token, g.read_creds(conn.encrypted_credentials).get("property") or "")
    except Exception:  # noqa: BLE001 - a 403 on a read-only grant means "cannot judge"
        return None


def collect(conn, access_token: str | None = None, client: httpx.Client | None = None,
            today=None) -> dict:
    """Every fact the panel needs, plus the checks computed from them."""
    creds = g.read_creds(conn.encrypted_credentials) if conn else {}
    property_url = creds.get("property") or ""
    scopes = creds.get("scopes") or ""
    probes = probe_schemes(property_url, client=client) if property_url else None
    robots = read_robots(property_url, client=client) if property_url else None
    sitemaps = read_sitemaps(conn, access_token) if conn else None
    sites = []
    if access_token:
        try:
            sites = g.list_sites(access_token)
        except Exception:  # noqa: BLE001
            sites = []
    checks = fixer.run_all(property_url=property_url, sites=sites, probes=probes,
                           robots=robots, sitemaps=sitemaps, scopes=scopes,
                           last_sync_at=getattr(conn, "sync_attempted_at", None),
                           sync_rows=getattr(conn, "sync_rows", None), today=today)
    return {"property": property_url, "probes": probes, "robots": robots,
            "sitemaps": sitemaps, "checks": checks, "summary": fixer.summarise(checks)}

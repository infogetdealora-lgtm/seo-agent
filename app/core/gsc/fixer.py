"""Item 11: the seven Search Console checks and what can actually be fixed.

Ahmed's item is "ظهور يصلّح إعدادات Search Console للعملاء تلقائيًا". The
honest split, and the reason this module reports a `fix` per check:

  auto   the API can change it (a sitemap submission; a wider permission grant)
  manual the check is diagnosed, but only the site owner can change it
         (ownership, http/https/www coverage, the verification file, robots.txt)
  none   nothing to fix

Every check is a pure function of the facts collected elsewhere, so the panel
can be tested without touching Google, and a check that cannot be judged says
so instead of guessing.
"""
from __future__ import annotations

from urllib.parse import urlsplit

OK, WARN, FAIL = "ok", "warn", "fail"

CHECK_KEYS = ("ownership", "coverage", "verification", "sitemap", "robots",
              "permission", "sync")


def _host_variants(property_url: str) -> tuple[str, str]:
    """(apex host, www host) for a property URL such as https://shop.test/."""
    host = (urlsplit(property_url if "://" in property_url else f"https://{property_url}")
            .hostname or "").lower()
    apex = host[4:] if host.startswith("www.") else host
    return apex, f"www.{apex}" if apex else ""


def _check(key: str, status: str, fix: str, **facts) -> dict:
    return {"key": key, "status": status, "fix": fix, "facts": facts}


def check_ownership(property_url: str, sites: list[str]) -> dict:
    """Is the property we sync from actually in this account's property list?"""
    if not property_url:
        return _check("ownership", FAIL, "manual", reason="no_property")
    listed = [s for s in sites or [] if s.rstrip("/") == property_url.rstrip("/")]
    if listed:
        return _check("ownership", OK, "none", property=property_url)
    return _check("ownership", FAIL, "manual", property=property_url, sites=list(sites or [])[:20])


def check_coverage(property_url: str, probes: dict | None) -> dict:
    """http, https and the www form: do they all land on one address?"""
    if not probes:
        return _check("coverage", WARN, "manual", reason="not_probed")
    apex, www = _host_variants(property_url)
    https_ok = (probes.get("https") or {}).get("status") in range(200, 400)
    http_ok = bool((probes.get("http") or {}).get("redirects_to_https"))
    www_ok = bool((probes.get("www") or {}).get("same_host_after_redirect"))
    if https_ok and http_ok and www_ok:
        return _check("coverage", OK, "none", apex=apex, www=www)
    return _check("coverage", FAIL, "manual", apex=apex, www=www,
                  https_ok=https_ok, http_ok=http_ok, www_ok=www_ok, probes=probes)


def check_verification(property_url: str, probes: dict | None) -> dict:
    """A domain property covers both schemes; a URL-prefix property must be https."""
    if not property_url:
        return _check("verification", FAIL, "manual", reason="no_property")
    if property_url.startswith("sc-domain:"):
        return _check("verification", OK, "none", kind="domain")
    if not property_url.startswith("https://"):
        return _check("verification", FAIL, "manual", kind="url_prefix",
                      reason="property_is_http", property=property_url)
    status = ((probes or {}).get("https") or {}).get("status")
    if status in range(200, 400):
        return _check("verification", OK, "none", kind="url_prefix")
    return _check("verification", WARN, "manual", kind="url_prefix", reason="https_unreachable")


def check_sitemap(sitemaps: list | None, robots_sitemaps: list | None) -> dict:
    """Does Search Console know a sitemap, and does robots.txt point at a new one?"""
    if sitemaps is None:
        return _check("sitemap", WARN, "manual", reason="not_read")
    known = {s.get("path", "").rstrip("/") for s in sitemaps}
    declared = [u.rstrip("/") for u in (robots_sitemaps or [])]
    missing = [u for u in declared if u not in known]
    if not known and not declared:
        return _check("sitemap", FAIL, "manual", reason="none_anywhere")
    if missing:
        # this is the one setting the API can fix for the owner
        return _check("sitemap", WARN, "auto", known=sorted(known), missing=missing)
    return _check("sitemap", OK, "none", known=sorted(known))


def check_robots(robots: dict | None) -> dict:
    """robots.txt reachable, not blocking the site, and pointing at a sitemap."""
    if not robots:
        return _check("robots", WARN, "manual", reason="not_read")
    if robots.get("status") not in range(200, 300):
        return _check("robots", FAIL, "manual", reason="unreachable",
                      http_status=robots.get("status"))
    if robots.get("blocks_all"):
        return _check("robots", FAIL, "manual", reason="blocks_all")
    if not robots.get("sitemaps"):
        return _check("robots", WARN, "manual", reason="no_sitemap_line")
    return _check("robots", OK, "none", sitemaps=robots.get("sitemaps"))


def check_permission(scopes: str | None) -> dict:
    """Read-only can diagnose; only the write scope can submit a sitemap."""
    from app.core.gsc.google import has_write
    if has_write(scopes):
        return _check("permission", OK, "none", write=True)
    return _check("permission", WARN, "auto", write=False, reason="read_only")


def check_sync(last_sync_at=None, sync_rows: int | None = None, today=None) -> dict:
    """The last sync is our own record: stale data looks like a Search Console problem."""
    import datetime as dt
    if not last_sync_at:
        return _check("sync", FAIL, "manual", reason="never")
    today = today or dt.date.today()
    when = last_sync_at.date() if hasattr(last_sync_at, "date") else last_sync_at
    days = (today - when).days
    if days <= 8 and (sync_rows or 0) > 0:
        return _check("sync", OK, "none", days=days, rows=sync_rows)
    reason = "stale" if days > 8 else "empty"
    return _check("sync", WARN, "manual", days=days, rows=sync_rows or 0, reason=reason)


def run_all(*, property_url: str, sites: list[str] | None = None,
            probes: dict | None = None, robots: dict | None = None,
            sitemaps: list | None = None, scopes: str | None = None,
            last_sync_at=None, sync_rows: int | None = None, today=None) -> list[dict]:
    """All seven checks, in the order the panel shows them."""
    robots_sitemaps = (robots or {}).get("sitemaps") or []
    return [
        check_ownership(property_url, sites or []),
        check_coverage(property_url, probes),
        check_verification(property_url, probes),
        check_sitemap(sitemaps, robots_sitemaps),
        check_robots(robots),
        check_permission(scopes),
        check_sync(last_sync_at, sync_rows, today=today),
    ]


def summarise(checks: list[dict]) -> dict:
    """Counts for the card: how many of the seven are healthy."""
    counts = {OK: 0, WARN: 0, FAIL: 0}
    for c in checks:
        counts[c["status"]] = counts.get(c["status"], 0) + 1
    auto = [c["key"] for c in checks if c["fix"] == "auto"]
    return {"total": len(checks), "ok": counts[OK], "warn": counts[WARN],
            "fail": counts[FAIL], "auto_fixable": auto}

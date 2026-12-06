"""Tracking and measurement: the tags a site needs before its data means anything.

The app already reads Search Console. GA4 and the TikTok pixel were the two
gaps an owner had to close by hand: install a tag in the site's HTML and hope
it fires. This module takes the identifiers the owner already has, checks the
live page for them, and reports what is actually installed (Ahmed, 2026-12-04).
"""
from __future__ import annotations

import json
import re

from app.core.codes import checks

GA4_RE = re.compile(r"^G-[A-Z0-9]{4,20}$")
TT_EVENT_RE = re.compile(r"ttq\.track\(\s*['\"]([A-Za-z0-9_]{2,40})['\"]")
GA_EVENT_RE = re.compile(r"gtag\(\s*['\"]event['\"]\s*,\s*['\"]([A-Za-z0-9_]{2,40})['\"]")
TIKTOK_RE = re.compile(r"^[A-Z0-9]{15,25}$")

META_RE = re.compile(r"^[0-9]{15,16}$")
SNAP_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
X_RE = re.compile(r"^[a-z0-9]{4,10}$")

# platform -> (settings key, script signatures that prove the platform's base code)
EXTRA = {
    "meta": ("meta_pixel_id", ("connect.facebook.net", "fbevents.js")),
    "snap": ("snap_pixel_id", ("sc-static.net/scevent", "snaptr(")),
    "x": ("x_pixel_id", ("static.ads-twitter.com/uwt.js", "twq(")),
}

GA4_KEY = "ga4_measurement_id"
TIKTOK_KEY = "tiktok_pixel_id"
LAST_CHECK_KEY = "tracking_last_check"


def normalize_ga4(value: str) -> str:
    """'g-ab12cd34' / 'G-AB12CD34 ' -> 'G-AB12CD34'; '' when it is not a GA4 id."""
    text = (value or "").strip().upper().replace(" ", "")
    return text if GA4_RE.match(text) else ""


def normalize_tiktok(value: str) -> str:
    """A TikTok pixel id is a long upper-case alphanumeric string."""
    text = (value or "").strip().upper().replace(" ", "")
    return text if TIKTOK_RE.match(text) else ""


def normalize_meta(value: str) -> str:
    """Meta (Facebook) pixel id: 15-16 digits."""
    text = (value or "").strip().replace(" ", "")
    return text if META_RE.match(text) else ""


def normalize_snap(value: str) -> str:
    """Snapchat pixel id: a UUID."""
    text = (value or "").strip().lower().replace(" ", "")
    return text if SNAP_RE.match(text) else ""


def normalize_x(value: str) -> str:
    """X (Twitter) pixel id: 4-10 lower-case letters and digits, e.g. o1abc."""
    text = (value or "").strip().lower().replace(" ", "")
    return text if X_RE.match(text) else ""


NORMALIZERS = {"meta": normalize_meta, "snap": normalize_snap, "x": normalize_x}


def check_extra(html: str, ids: dict) -> dict:
    """Per platform: id_found (the id itself is in the HTML), script_found."""
    out = {}
    for name, value in ids.items():
        if not value or name not in EXTRA:
            continue
        sigs = EXTRA[name][1]
        out[name] = {"id_found": value in html,
                     "script_found": any(x in html for x in sigs)}
    return out


def check_site(base_url: str, ga4_id: str = "", tiktok_id: str = "",
               client=None, extra_ids: dict | None = None) -> dict:
    """Fetch the site's home page and say which tags are really there.

    Found means the identifier itself is in the HTML (a tag manager snippet
    that loads it later cannot be proven from HTML alone, so we say so).
    """
    result: dict = {"checked": True, "status": None, "error": "", "ga4": None,
                    "tiktok_id_found": None, "tiktok_script_found": None,
                    "events_tiktok": [], "events_ga4": [], "ttq_present": None}
    client = client or checks.make_client()
    page = checks.fetch_page(client, base_url)
    html = page.get("html") or ""
    result["status"] = page.get("status")
    result["error"] = page.get("error") or ""
    if ga4_id:
        result["ga4"] = (ga4_id in html) or (f"gtag/js?id={ga4_id}" in html)
    if tiktok_id:
        result["tiktok_id_found"] = tiktok_id in html
        result["tiktok_script_found"] = ("analytics.tiktok.com" in html
                                         or "i18n/pixel/events.js" in html)
        # event-level: which events the page itself sends (code, not delivery)
        result["ttq_present"] = "ttq" in html
        result["events_tiktok"] = sorted(set(TT_EVENT_RE.findall(html)))[:20]
    result["events_ga4"] = sorted(set(GA_EVENT_RE.findall(html)))[:20]
    result["extra"] = check_extra(html, extra_ids or {})
    return result


def load(db, project_id: int) -> dict:
    from app.core.projsettings import get_value
    raw = get_value(db, project_id, LAST_CHECK_KEY, "")
    last = {}
    if raw:
        try:
            last = json.loads(raw)
        except ValueError:
            last = {}
    return {"ga4": get_value(db, project_id, GA4_KEY, ""),
            "tiktok": get_value(db, project_id, TIKTOK_KEY, ""),
            "extra": {n: get_value(db, project_id, k, "") for n, (k, _) in EXTRA.items()},
            "last": last}


def save(db, project_id: int, ga4_id: str, tiktok_id: str, result: dict,
         extra_ids: dict | None = None) -> None:
    from app.core.projsettings import set_value
    set_value(db, project_id, GA4_KEY, ga4_id)
    set_value(db, project_id, TIKTOK_KEY, tiktok_id)
    for name, (key, _) in EXTRA.items():
        if extra_ids is not None:
            set_value(db, project_id, key, extra_ids.get(name, ""))
    set_value(db, project_id, LAST_CHECK_KEY, json.dumps(result, ensure_ascii=False))

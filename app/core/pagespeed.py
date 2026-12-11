"""Google PageSpeed Insights API v5 client.

Fetches Lighthouse category scores + Core Web Vitals for a URL.
Free API; a key is recommended (settings.pagespeed_api_key) but it also
works keyless at a lower quota. No health-score impact: results are shown
as their own report panel (decision recorded in the phase-1 report)."""
import httpx

API_URL = "https://www.googleapis.com/pagespeedonline/v5/runPagespeed"
CATEGORIES = ["performance", "accessibility", "best-practices", "seo"]
_METRICS = {
    "first-contentful-paint": "fcp",
    "largest-contentful-paint": "lcp",
    "total-blocking-time": "tbt",
    "cumulative-layout-shift": "cls",
    "speed-index": "si",
    "interactive": "tti",
}
_CATEGORY_KEYS = (("performance", "performance"),
                  ("accessibility", "accessibility"),
                  ("best-practices", "best_practices"),
                  ("seo", "seo"))


def run_pagespeed(url: str, api_key: str = "", strategy: str = "mobile",
                  timeout: int = 90) -> dict:
    params = [("url", url), ("strategy", strategy)]
    params += [("category", c) for c in CATEGORIES]
    if api_key:
        params.append(("key", api_key))
    try:
        resp = httpx.get(API_URL, params=params, timeout=timeout)
        resp.raise_for_status()
    except httpx.HTTPStatusError as e:
        # httpx exception messages embed the full request URL, key included;
        # this error is stored and shown to users, so keep it key-free.
        # The API's own reason matters (quota vs key), so carry it, redacted.
        detail = ""
        try:
            body = e.response.json()
            detail = ((body.get("error") or {}).get("message") or "")[:160]
        except Exception:  # noqa: BLE001 - a body that is not JSON tells us nothing
            detail = ""
        if api_key and detail:
            detail = detail.replace(api_key, "***")
        msg = f"HTTP {e.response.status_code}"
        raise RuntimeError(f"{msg}: {detail}" if detail else msg) from None
    except httpx.HTTPError:
        raise RuntimeError("pagespeed network error") from None
    data = resp.json()
    if "error" in data:
        msg = (data["error"] or {}).get("message", "pagespeed api error")
        if api_key:
            msg = msg.replace(api_key, "***")
        raise RuntimeError(msg[:200])
    lr = data.get("lighthouseResult") or {}
    cats = lr.get("categories") or {}
    scores = {}
    for api_name, short in _CATEGORY_KEYS:
        c = cats.get(api_name) or {}
        scores[short] = (round(c["score"] * 100)
                         if c.get("score") is not None else None)
    audits = lr.get("audits") or {}
    metrics = {}
    for name, short in _METRICS.items():
        a = audits.get(name) or {}
        metrics[short] = {"display": a.get("displayValue") or "",
                          "value": a.get("numericValue")}
    field = {}
    le = data.get("loadingExperience") or {}
    if le.get("metrics"):
        field = {
            "overall_category": le.get("overall_category"),
            "metrics": {k: {"category": (v or {}).get("category"),
                            "percentile": (v or {}).get("percentile")}
                        for k, v in le["metrics"].items()},
        }
    # The audits that matter: failing, or worth knowing about, biggest first.
    keep = ("largest-contentful-paint", "total-blocking-time", "cumulative-layout-shift",
            "first-contentful-paint", "speed-index", "server-response-time",
            "render-blocking-resources", "unused-javascript", "unused-css-rules",
            "uses-optimized-images", "modern-image-formats", "uses-responsive-images",
            "total-byte-weight", "dom-size", "mainthread-work-breakdown",
            "bootup-time", "font-display", "legacy-javascript", "third-party-summary")
    top = []
    for name in keep:
        a = audits.get(name) or {}
        score = a.get("score")
        if score is None or score >= 1:
            continue
        top.append({"id": name, "title": (a.get("title") or "")[:120],
                    "score": score, "display": (a.get("displayValue") or "")[:40]})
    top.sort(key=lambda x: (x["score"] if x["score"] is not None else 1))
    return {"scores": scores, "metrics": metrics, "field": field,
            "audits": top[:12],
            "lighthouse_version": lr.get("lighthouseVersion")}

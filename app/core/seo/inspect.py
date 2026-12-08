"""The page inspector: twelve measured facts about one URL (ج-16).

Every number comes from the page as it answered just now: the HTML we fetched,
its size, how long the fetch took, and what is inside it. Nothing here is
estimated and nothing is guessed: a page that could not be read returns the
reason and no numbers, so the screen can say "not measured" instead of
printing a zero.

The reading itself is the crawler's own `extract_page`, the same code the audit
uses, so a figure on this screen and the same figure in an issue can never
disagree.
"""
from __future__ import annotations

import re
from urllib.parse import urlparse

from app.core.compare.pages import _kw_hits, schema_types
from app.core.crawler.extract import extract_page
from app.core.crawler.fetch import fetch

UA = "ZuhoorBot/1.0 (+https://zuhoor.app/bot)"


def _density(hits: int, keyword: str, words: int) -> float:
    """Share of the page's words that the keyword accounts for, in percent."""
    if not hits or not words:
        return 0.0
    kw_words = len(re.findall(r"\S+", (keyword or "").strip()))
    return round((hits * max(1, kw_words)) * 100.0 / words, 2)


def _main_text(html: str, url: str) -> tuple:
    """The article without the chrome, from trafilatura (ج-17).

    trafilatura (Apache-2.0) is one of the accepted libraries on the owner's
    list: it strips navigation, footers and ads, so keyword density is measured
    on the text a reader actually reads instead of on menus. It is imported
    here, not at module load, because the 512MB instance should not pay for it
    unless someone opens the inspector. Absent or broken, the page's own text
    is used and `text_source` says so.
    """
    try:
        import trafilatura
        text = trafilatura.extract(html or "", url=url, include_comments=False,
                                   include_tables=False, favor_precision=True) or ""
    except Exception:  # noqa: BLE001 - a missing or broken library is a fallback
        return "", ""
    text = text.strip()
    return (text, "trafilatura") if text else ("", "")


def inspect(url: str, keyword: str = "", timeout: float = 20.0) -> dict:
    """Fetch one URL and measure it. Returns a dict with an `error` key.

    `error` is "" when the page was read. Otherwise it says why not, and every
    measurement stays None: a failed fetch is not a page with zero words.
    """
    import httpx

    target = (url or "").strip()
    out = {"url": target, "final_url": "", "status": None, "load_ms": None,
           "bytes": None, "error": "", "title": "", "title_len": None,
           "meta": "", "meta_len": None, "canonical": None, "canonical_ok": None,
           "lang": "", "robots": "", "h1": "", "h1_count": None, "headings": {},
           "word_count": None, "links_internal": None, "links_external": None,
           "links_internal_sample": [], "links_external_sample": [],
           "images": None, "images_missing_alt": None,
           "images_missing_alt_sample": [], "schema_types": [], "schema_valid": None,
           "schema_error": "",
           "keyword": (keyword or "").strip(), "keyword_hits": None,
           "keyword_density": None, "main_words": None, "text_source": "",
           "source": "html"}
    if not target:
        out["error"] = "no_url"
        return out
    if not re.match(r"^https?://", target, re.I):
        target = "https://" + target
    out["url"] = target
    try:
        with httpx.Client(follow_redirects=True, timeout=timeout,
                          headers={"User-Agent": UA}) as client:
            res = fetch(client, target, timeout=timeout)
    except Exception:  # noqa: BLE001 - a broken fetch is a reported state
        out["error"] = "network"
        return out
    out["final_url"] = res.get("final_url") or target
    out["status"] = res.get("status")
    out["load_ms"] = res.get("load_ms")
    if res.get("error"):
        out["error"] = res["error"]
        return out
    html = res.get("html") or ""
    if not html:
        out["error"] = "empty"
        return out
    out["bytes"] = len(html.encode("utf-8", "ignore"))

    data = extract_page(html, out["final_url"], out["final_url"])
    extras = data.get("extras") or {}
    levels = (extras.get("a11y") or {}).get("heading_levels") or []
    counts = {}
    for level in levels:
        counts[f"h{level}"] = counts.get(f"h{level}", 0) + 1
    title = data.get("title") or ""
    meta = data.get("meta_description") or ""
    links = data.get("links") or []
    internal = data.get("internal_links") or []
    external = [l for l in links if l not in set(internal)]
    images_missing = data.get("images_missing_alt") or []
    text = data.get("text") or ""
    words = data.get("word_count") or 0
    main_text, text_source = _main_text(html, out["final_url"])
    read_text = main_text or text
    read_words = len(read_text.split()) if main_text else words
    hits = _kw_hits(read_text, out["keyword"])

    out.update({
        "title": title, "title_len": len(title),
        "meta": meta, "meta_len": len(meta),
        "canonical": data.get("canonical"),
        "canonical_ok": bool(data.get("canonical")
                             and urlparse(data["canonical"]).netloc),
        "lang": data.get("lang") or "",
        "robots": data.get("robots_meta") or "",
        "h1": data.get("h1") or "", "h1_count": data.get("h1_count") or 0,
        "headings": counts,
        "word_count": words,
        "links_internal": len(internal), "links_external": len(external),
        "links_internal_sample": internal[:5], "links_external_sample": external[:5],
        "images": len(images_missing) + _images_with_alt(html),
        "images_missing_alt": len(images_missing),
        "images_missing_alt_sample": images_missing[:5],
        "schema_types": schema_types(data.get("schema_json")),
        "schema_valid": data.get("schema_valid"),
        "schema_error": data.get("schema_error") or "",
        "keyword_hits": hits if out["keyword"] else None,
        "keyword_density": (_density(hits, out["keyword"], read_words)
                            if out["keyword"] else None),
        "main_words": len(main_text.split()) if main_text else None,
        "text_source": text_source or "html",
    })
    return out


def _images_with_alt(html: str) -> int:
    """Images that carry an alt attribute, so the screen can show the total.

    Counted from the markup rather than from the extractor's missing list,
    because "12 images, 3 without alt" is the fact a person acts on.
    """
    tags = re.findall(r"<img\b[^>]*>", html or "", re.I)
    with_alt = [t for t in tags if re.search(r"\balt\s*=", t, re.I)]
    return len(with_alt)

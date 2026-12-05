#!/usr/bin/env python3
"""Run the AEO/GEO readiness audit on a live site and print the result.

    python scripts/aeo_audit.py https://couponatkom.com --json out/coupon.json

Inside ظهور the same two modules are called from a route; this script is how
they are exercised without a database.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import sys
from urllib.parse import urljoin, urlparse

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.core.geo import aeo_score, crawlers  # noqa: E402


def sample_paths(html: str, base: str, limit: int = 3) -> list:
    """A couple of real content URLs, so the robots check is not only "/"."""
    import re
    host = urlparse(base).hostname or ""
    paths = []
    for href in re.findall(r'href=["\'](/[^"\'#?]{2,80})["\']', html or ""):
        if href.startswith(("//", "/wp-", "/cdn-cgi")):
            continue
        if href not in paths:
            paths.append(href)
        if len(paths) >= limit:
            break
    return ["/"] + paths


def llms_draft(base: str, page: dict) -> str:
    """A ready-to-upload llms.txt skeleton from what the page says about itself."""
    host = urlparse(base).hostname or base
    name = (page.get("og_title") or page.get("title") or host).split("|")[0].split("-")[0].strip()
    desc = (page.get("meta_description") or "").strip()
    lines = [f"# {name}", ""]
    if desc:
        lines += [f"> {desc}", ""]
    lines += ["## الصفحات الأساسية", ""]
    lines += [f"- [{page.get('title') or 'الرئيسية'}]({base.rstrip('/')}/): {desc[:120] or 'الصفحة الرئيسية'}"]
    return "\n".join(lines) + "\n"


def robots_patch() -> str:
    return ("# زواحف محركات الإجابات: مسموح لها تقرأ المحتوى\n"
            "User-agent: OAI-SearchBot\nAllow: /\n\n"
            "User-agent: ChatGPT-User\nAllow: /\n\n"
            "User-agent: ClaudeBot\nAllow: /\n\n"
            "User-agent: PerplexityBot\nAllow: /\n\n"
            "User-agent: Google-Extended\nAllow: /\n")


def run(url: str) -> dict:
    base = url if url.startswith(("http://", "https://")) else "https://" + url
    home = crawlers.default_fetch(base + "/")
    paths = sample_paths(home.get("text", ""), base)
    access = crawlers.audit_access(base, paths=paths)
    page = aeo_score.extract(home.get("text", ""))
    result = aeo_score.score(access, page)
    return {
        "url": base,
        "checked_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
        "access": access,
        "page": {k: v for k, v in page.items() if k != "paragraphs"},
        "result": result,
        "fixes": {"robots_block": robots_patch(),
                  "llms_draft": llms_draft(base, page)},
    }


def summary(data: dict) -> str:
    r = data["result"]
    lines = [f"## {data['url']} — {r['score']}/100 ({r['grade']})", ""]
    for c in r["categories"]:
        lines.append(f"- {c['label']}: {c['score']}/100 (وزن {c['weight']}%)")
    blocked = [b["agent"] for b in data["access"]["bots"]
               if b["state"] == "blocked"]
    lines += ["", f"زواحف مقفولة: {', '.join(blocked) if blocked else 'مفيش'}",
              f"llms.txt: {'موجود' if data['access']['llms']['present'] else 'مفقود'}"
              f" ({data['access']['llms']['bytes']} بايت)",
              f"سكيما: {', '.join(data['page']['types']) or 'مفيش'}", "",
              "### أهم الإصلاحات"]
    for i in r["issues"][:8]:
        lines.append(f"- [{i['severity']}] {i['title']} → {i['fix']}")
    return "\n".join(lines)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("urls", nargs="+")
    ap.add_argument("--json", dest="out", default="")
    args = ap.parse_args()
    results = []
    for u in args.urls:
        data = run(u)
        results.append(data)
        print(summary(data))
        print()
    if args.out:
        os.makedirs(os.path.dirname(args.out) or ".", exist_ok=True)
        with open(args.out, "w", encoding="utf-8") as fh:
            json.dump(results if len(results) > 1 else results[0], fh,
                      ensure_ascii=False, indent=1)
        print(f"JSON: {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

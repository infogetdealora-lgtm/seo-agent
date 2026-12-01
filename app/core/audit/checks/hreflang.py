from ..base import register, Check


def run(ctx):
    out = []
    by_url = {p.url.rstrip("/"): p for p in ctx.ok_pages}
    for p in ctx.ok_pages:
        hrefs = (p.schema_json or {}).get("hreflangs") or []
        if not hrefs:
            continue
        langs = [h["hreflang"] for h in hrefs]
        if len(langs) != len(set(langs)):
            out.append({"check_id": "hreflang_duplicate", "severity": "medium",
                        "page_id": p.id, "details": {"url": p.url, "langs": langs}})
        for h in hrefs:
            target = by_url.get(h["href"].rstrip("/"))
            if target is not None:
                back = (target.schema_json or {}).get("hreflangs") or []
                if not any(b["href"].rstrip("/") == p.url.rstrip("/") for b in back):
                    out.append({"check_id": "hreflang_not_reciprocal", "severity": "medium",
                                "page_id": p.id,
                                "details": {"url": p.url, "target": h["href"]}})
    return out


register(Check("hreflang_duplicate", "medium", "hreflang مكرر", "Duplicate hreflang",
               "كود اللغة نفسه متكرر في hreflang.", "The same hreflang code appears twice.",
               "أعلن كل لغة مرة واحدة.", "Declare each language once.", run))
register(Check("hreflang_not_reciprocal", "medium", "hreflang غير متبادل", "Non-reciprocal hreflang",
               "صفحة الهدف لا تعيد الإشارة إلى هذه الصفحة.", "The target page does not link back.",
               "أضف الإشارة العكسية في صفحة الهدف.", "Add the return tag on the target page.", run))

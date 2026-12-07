from ..base import register, Check


def run(ctx):
    out = []
    by_url = {p.url.rstrip("/"): p for p in ctx.ok_pages}
    multilingual = len({(p.lang or "").lower() for p in ctx.ok_pages if p.lang}) > 1
    declared = False
    for p in ctx.ok_pages:
        hrefs = (p.schema_json or {}).get("hreflangs") or []
        if not hrefs:
            continue
        declared = True
        langs = [h["hreflang"] for h in hrefs]
        codes = {l.lower() for l in langs}
        # x-default is the catch-all for every language not listed (R271).
        # Two or more locales without it leave the fallback to the search
        # engine's guess, which is what the rule asks you to prevent.
        if len(codes - {"x-default"}) >= 2 and "x-default" not in codes:
            out.append({"check_id": "hreflang_no_xdefault", "severity": "medium",
                        "page_id": p.id,
                        "details": {"url": p.url, "langs": sorted(codes)}})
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
    if multilingual and not declared:
        # The site serves more than one <html lang> but declares no hreflang at
        # all: the variants may exist without being declared, or the site may
        # simply have one language per section. That is not a missing signal,
        # it is a question the crawl cannot answer (R270).
        home = ctx.ok_pages[0]
        out.append({"check_id": "hreflang_unknown", "severity": "info",
                    "page_id": home.id,
                    "details": {"langs": sorted({(p.lang or "").lower()
                                                 for p in ctx.ok_pages if p.lang})}})
    return out


register(Check("hreflang_duplicate", "medium", "hreflang مكرر", "Duplicate hreflang",
               "كود اللغة نفسه متكرر في hreflang.", "The same hreflang code appears twice.",
               "أعلن كل لغة مرة واحدة.", "Declare each language once.", run))
register(Check("hreflang_no_xdefault", "medium", "لا يوجد x-default في hreflang",
               "No x-default hreflang",
               "الموقع يعلن أكثر من لغة دون قيمة x-default، فلا توجد نسخة احتياطية لأي لغة غير معلنة.",
               "Several locales are declared without an x-default, so there is no fallback for unlisted languages.",
               "أضف hreflang=\"x-default\" للنسخة التي تخدم باقي اللغات.",
               "Add hreflang=\"x-default\" to the page that serves the remaining languages.", run))
register(Check("hreflang_unknown", "info", "لا يمكن تحديد hreflang",
               "Cannot determine hreflang",
               "الموقع يحتوي أكثر من لغة في وسم lang ولا يوجد أي hreflang معلن، فلا يمكن الحكم على وجود النسخ اللغوية من عدمه.",
               "The site uses more than one html lang but declares no hreflang, so the variants cannot be confirmed.",
               "إن وُجدت نسخ لغوية، فأعلنها بـhreflang أو في السايتماب.", "If variants exist, declare them with hreflang or in the sitemap.", run))
register(Check("hreflang_not_reciprocal", "medium", "hreflang غير متبادل", "Non-reciprocal hreflang",
               "صفحة الهدف لا تعيد الإشارة إلى هذه الصفحة.", "The target page does not link back.",
               "أضف الإشارة العكسية في صفحة الهدف.", "Add the return tag on the target page.", run))

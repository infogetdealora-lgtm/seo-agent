"""Accessibility checks that need only the HTML the crawl already has.

The browser pass measures what only a rendered page can show (focus, contrast,
touch size). The bypass-blocks rules (R220/R221) are in the markup: a skip
link, a main landmark, or neither over a page full of repeated navigation.
"""
from ..base import register, Check

# A page with fewer links than this has no repeated block worth skipping.
NAV_LINKS = 10


def run_bypass_blocks(ctx):
    out = []
    for p in ctx.ok_pages:
        a = (p.extras or {}).get("a11y") or {}
        if not a:
            continue                      # older rows: no measurement, no guess
        if a.get("skip_link") or a.get("main"):
            continue                      # one of the two ways past the chrome
        if int(a.get("links") or 0) < NAV_LINKS:
            continue
        out.append({"check_id": "skip_link_missing", "severity": "medium",
                    "page_id": p.id,
                    "details": {"url": p.url, "links": a.get("links"),
                                "nav": bool(a.get("nav"))}})
    return out


register(Check("skip_link_missing", "medium",
               "مفيش طريقة لتخطي القائمة المتكررة", "No way past the repeated navigation",
               "الصفحة فيها قائمة روابط طويلة ومفيش رابط «تخطي» ولا معلم main، فمستخدم الكيبورد أو قارئ الشاشة لازم يعدّي على نفس القائمة في كل صفحة قبل ما يوصل للمحتوى. دي WCAG 2.4.1 (مستوى A) — R220/R221.",
               "The page carries a long navigation and has neither a skip link nor a main landmark, so a keyboard or screen-reader user crosses the same menu on every page before reaching the content. This is WCAG 2.4.1 (level A) — R220/R221.",
               "أضف رابط «تخطي إلى المحتوى» أول الصفحة يشير لـ#main، وغلّف المحتوى في <main>.",
               "Add a \"skip to content\" link as the first thing on the page pointing at #main, and wrap the content in <main>.",
               run_bypass_blocks))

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
               "لا توجد طريقة لتخطي القائمة المتكررة", "No way past the repeated navigation",
               "الصفحة تحتوي قائمة روابط طويلة ولا يوجد رابط «تخطي» ولا معلم main، فمستخدم الكيبورد أو قارئ الشاشة يمر على نفس القائمة في كل صفحة قبل أن يصل إلى المحتوى. هذه WCAG 2.4.1 (مستوى A) — R220/R221.",
               "The page carries a long navigation and has neither a skip link nor a main landmark, so a keyboard or screen-reader user crosses the same menu on every page before reaching the content. This is WCAG 2.4.1 (level A) — R220/R221.",
               "أضف رابط «تخطي إلى المحتوى» أول الصفحة يشير لـ#main، وغلّف المحتوى في <main>.",
               "Add a \"skip to content\" link as the first thing on the page pointing at #main, and wrap the content in <main>.",
               run_bypass_blocks))


def run_heading_structure(ctx):
    """R222/R223: the heading levels jump, so the structure is only visual."""
    out = []
    for p in ctx.ok_pages:
        levels = ((p.extras or {}).get("a11y") or {}).get("heading_levels") or []
        if len(levels) < 2:
            continue
        for i in range(1, len(levels)):
            if levels[i] - levels[i - 1] >= 2:
                out.append({"check_id": "heading_level_skipped", "severity": "low",
                            "page_id": p.id,
                            "details": {"url": p.url, "from": levels[i - 1],
                                        "to": levels[i], "levels": levels[:20]}})
                break   # one finding per page: the first jump is the message
    return out


register(Check("heading_level_skipped", "low",
               "ترتيب العناوين بيقفز مستوى", "Heading levels skip a step",
               "ترتيب العناوين يقفز من مستوى إلى مستوى أعلى منه باثنين (مثلًا h1 يليه h3)، فالبنية الواضحة للعين غير موجودة برمجيًا لقارئ الشاشة. هذه WCAG 1.3.1 (مستوى A) — R222/R223.",
               "The heading order jumps two levels at once (an h1 followed by an h3, say), so the structure the eye sees is not there programmatically for a screen reader. This is WCAG 1.3.1 (level A) — R222/R223.",
               "رتّب العناوين بالتدريج: h1 ثم h2 ثم h3، واستخدم CSS إن أردت حجم خط أصغر لا عنوانًا أعمق.",
               "Keep the heading order sequential: h1, then h2, then h3. Use CSS for a smaller size, not a deeper heading.", run_heading_structure))

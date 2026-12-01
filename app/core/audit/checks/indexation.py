from ..base import register, Check


def run(ctx):
    out = []
    ok_urls = {p.url for p in ctx.ok_pages}
    linked = set()
    for p in ctx.ok_pages:
        for l in (p.internal_links or []):
            linked.add(l.rstrip("/"))
    for p in ctx.ok_pages:
        if p.from_sitemap and "noindex" in (p.robots_meta or ""):
            out.append({"check_id": "noindex_in_sitemap", "severity": "high",
                        "page_id": p.id, "details": {"url": p.url}})
    for p in ctx.ok_pages:
        if p.url.rstrip("/") == ctx.base_url.rstrip("/"):
            continue
        if p.url.rstrip("/") not in linked and not p.from_sitemap:
            out.append({"check_id": "orphan_page", "severity": "medium",
                        "page_id": p.id, "details": {"url": p.url}})
    return out


register(Check("noindex_in_sitemap", "high", "صفحة noindex في الـ sitemap", "Noindex page in sitemap",
               "صفحة معلمة noindex لكنها موجودة في الـ sitemap — إشارات متضاربة لجوجل.",
               "A noindex page is listed in the sitemap; conflicting signals.",
               "شيلها من الـ sitemap أو شيل الـ noindex حسب نيتك.", "Remove it from the sitemap or drop noindex.", run))
register(Check("orphan_page", "medium", "صفحة يتيمة", "Orphan page",
               "مفيش أي رابط داخلي بيوصل للصفحة دي.", "No internal link reaches this page.",
               "اربطها من صفحات مناسبة (تصنيف/مقال).", "Link to it from relevant pages.", run))

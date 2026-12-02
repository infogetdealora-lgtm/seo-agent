from ..base import register, Check
from ..textwidth import pixel_width, META_PX_LIMIT


def run(ctx):
    out = []
    seen: dict[str, list] = {}
    for p in ctx.ok_pages:
        md = p.meta_description
        if not md:
            out.append({"check_id": "meta_missing", "severity": "medium",
                        "page_id": p.id, "details": {"url": p.url}})
        else:
            px = pixel_width(md)
            if px > META_PX_LIMIT:
                out.append({"check_id": "meta_too_long", "severity": "low",
                            "page_id": p.id, "details": {"url": p.url, "px": px,
                            "limit": META_PX_LIMIT}})
            elif len(md) < 50:
                out.append({"check_id": "meta_too_short", "severity": "low",
                            "page_id": p.id, "details": {"url": p.url, "len": len(md)}})
            seen.setdefault(md.strip(), []).append(p)
    for md, pages in seen.items():
        if len(pages) > 1:
            for p in pages:
                out.append({"check_id": "meta_duplicate", "severity": "medium",
                            "page_id": p.id,
                            "details": {"url": p.url,
                                        "duplicates": [x.url for x in pages]}})
    return out


register(Check("meta_missing", "medium", "وصف ميتا مفقود", "Missing meta description",
               "لا يوجد وصف؛ ستقتطع جوجل نصًا عشوائيًا.", "No description; Google shows random text.",
               "اكتب وصفًا جذابًا من 120-155 حرفًا لكل صفحة.", "Write a 120-155 char description per page.", run))
register(Check("meta_duplicate", "medium", "وصف ميتا مكرر", "Duplicate meta description",
               "الوصف نفسه على أكثر من صفحة.", "Same description on several pages.",
               "خصّص وصفًا لكل صفحة.", "Write a unique description per page.", run))
register(Check("meta_too_long", "low", "وصف ميتا طويل", "Meta description too long",
               "سيُقطع الوصف في النتائج.", "The description will be truncated.",
               "قصّره إلى نحو 155-160 حرفًا.", "Shorten it to about 155-160 characters.", run))
register(Check("meta_too_short", "low", "وصف ميتا قصير", "Meta description too short",
               "وصف قصير جدًا غير مقنع للزائر.", "Too short to convince a searcher.",
               "وسّعه إلى 120-155 حرفًا.", "Expand to 120-155 chars.", run))

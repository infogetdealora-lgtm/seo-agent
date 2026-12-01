from ..base import register, Check


def run(ctx):
    out = []
    for p in ctx.ok_pages:
        if (p.h1_count or 0) == 0:
            out.append({"check_id": "h1_missing", "severity": "medium",
                        "page_id": p.id, "details": {"url": p.url}})
        elif p.h1_count > 1:
            out.append({"check_id": "h1_multiple", "severity": "low",
                        "page_id": p.id, "details": {"url": p.url, "count": p.h1_count}})
    return out


register(Check("h1_missing", "medium", "H1 مفقود", "Missing H1",
               "الصفحة من غير عنوان رئيسي H1.", "The page has no main H1 heading.",
               "أضف H1 واحد بيوصف الصفحة.", "Add one descriptive H1.", run))
register(Check("h1_multiple", "low", "أكتر من H1", "Multiple H1",
               "فيه أكتر من H1 في الصفحة.", "The page has more than one H1.",
               "خلي H1 واحد والباقي H2/H3.", "Keep one H1; use H2/H3 for the rest.", run))

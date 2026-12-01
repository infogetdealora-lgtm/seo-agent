from ..base import register, Check


def run(ctx):
    return [{"check_id": "images_without_alt", "severity": "medium",
             "page_id": p.id,
             "details": {"url": p.url, "count": p.images_without_alt}}
            for p in ctx.ok_pages if (p.images_without_alt or 0) > 0]


register(Check("images_without_alt", "medium", "صور بدون نص بديل", "Images without alt text",
               "صور من غير alt بتضيع فرصة ظهور وبتضر بذوي الاحتياجات.",
               "Images without alt miss image search and hurt accessibility.",
               "أضف alt وصفي لكل صورة.", "Add descriptive alt text to every image.", run))

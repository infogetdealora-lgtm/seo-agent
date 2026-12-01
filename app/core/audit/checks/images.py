from ..base import register, Check


def run(ctx):
    return [{"check_id": "images_without_alt", "severity": "medium",
             "page_id": p.id,
             "details": {"url": p.url, "count": p.images_without_alt}}
            for p in ctx.ok_pages if (p.images_without_alt or 0) > 0]


register(Check("images_without_alt", "medium", "صور بدون نص بديل", "Images without alt text",
               "صور بلا نص بديل (alt) تُضيّع فرصة ظهور وتضر بذوي الاحتياجات الخاصة.",
               "Images without alt miss image search and hurt accessibility.",
               "أضف نصًا بديلًا وصفيًا لكل صورة.", "Add descriptive alt text to every image.", run))

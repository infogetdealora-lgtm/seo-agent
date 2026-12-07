from ..base import register, Check
from ..textwidth import pixel_width, TITLE_PX_LIMIT


def run(ctx):
    out = []
    seen: dict[str, list] = {}
    for p in ctx.ok_pages:
        if not p.title or not p.title.strip():
            out.append({"check_id": "title_missing", "severity": "high",
                        "page_id": p.id, "details": {"url": p.url}})
        else:
            px = pixel_width(p.title)
            if px > TITLE_PX_LIMIT:
                out.append({"check_id": "title_too_long", "severity": "medium",
                            "page_id": p.id, "details": {"url": p.url, "px": px,
                            "limit": TITLE_PX_LIMIT, "title": p.title}})
            elif len(p.title.strip()) < 20:
                out.append({"check_id": "title_too_short", "severity": "low",
                            "page_id": p.id, "details": {"url": p.url, "title": p.title}})
            seen.setdefault(p.title.strip(), []).append(p)
    for title, pages in seen.items():
        if len(pages) > 1:
            for p in pages:
                out.append({"check_id": "title_duplicate", "severity": "high",
                            "page_id": p.id,
                            "details": {"url": p.url, "title": title,
                                        "duplicates": [x.url for x in pages]}})
    return out


register(Check("title_missing", "high", "عنوان مفقود", "Missing title",
               "الصفحة بلا وسم عنوان؛ ستعرض جوجل عنوانًا من عندها.", "Page has no <title>; Google will invent one.",
               "أضف عنوانًا فريدًا ووصفيًا لكل صفحة.", "Add a unique, descriptive <title> to each page.", run))
register(Check("title_duplicate", "high", "عنوان مكرر", "Duplicate title",
               "أكثر من صفحة بالعنوان نفسه يُضعف ظهورها.", "Several pages share one title, weakening both.",
               "اجعل لكل صفحة عنوانًا مختلفًا يعكس محتواها.", "Give each page a distinct title.", run))
register(Check("title_too_long", "medium", "عنوان أطول من اللازم", "Title too long",
               "جوجل بتقطع العنوان في نتائج البحث حسب عرض الجهاز، فمفيش حد رسمي لعدد الحروف.",
               "Google truncates the title link to fit the device width; there is no official character limit.",
               "قصّره لحوالي 50-60 حرف كإرشاد عملي (ليس حدًا رسميًا من جوجل) ليظهر كاملًا على الموبايل.",
               "Shorten it to about 50-60 characters as a practical guideline, not a Google limit, so it shows whole on mobile.", run))
register(Check("title_too_short", "low", "عنوان قصير جدًا", "Title too short",
               "عنوان قصير جدًا لا يستغل مساحة النتائج.", "Very short titles waste snippet space.",
               "وسّع العنوان بكلمات وصفية.", "Expand with descriptive words.", run))

from ..base import register, Check

THIN_WORDS = 200


def run(ctx):
    return [{"check_id": "thin_page", "severity": "low", "page_id": p.id,
             "details": {"url": p.url, "word_count": p.word_count}}
            for p in ctx.ok_pages
            if (p.word_count or 0) < THIN_WORDS and "noindex" not in (p.robots_meta or "")]


register(Check("thin_page", "low", "محتوى ضعيف", "Thin content",
               "تحتوي الصفحة على كلمات قليلة جدًا.", "The page has very few words.",
               "وسّع المحتوى أو ادمجه في صفحة أقوى.", "Expand it or merge into a stronger page.", run))

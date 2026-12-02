"""Registry entries for issues recorded during the crawl itself (not by
page-content checks), so reports show proper titles, explanations and fixes
instead of raw check ids."""
from ..base import register, Check


def run(ctx):  # nothing to compute: these issues are created by the crawler
    return []


register(Check("broken_link", "high", "رابط مكسور", "Broken link",
               "الصفحة تُرجع خطأ (404 أو 500). الروابط المكسورة تهدر زحف جوجل وتضر تجربة الزائر وترتيب الصفحات المرتبطة بها.",
               "The page returns an error (404 or 500). Broken links waste Google crawl budget, hurt visitors, and drag down the pages linking to them.",
               "أصلح الرابط ليشير إلى صفحة تعمل، أو احذفه، أو أعد التوجيه (301) إلى أقرب صفحة بديلة.",
               "Fix the link to a working page, remove it, or 301-redirect it to the closest alternative.", run))
register(Check("fetch_error", "high", "تعذر جلب الصفحة", "Page fetch failed",
               "تعذر على الزاحف جلب الصفحة (مهلة أو خطأ اتصال).",
               "The crawler could not fetch the page (timeout or connection error).",
               "تحقق من استقرار الاستضافة وسرعة الاستجابة، وأعد الفحص.",
               "Check hosting stability and response time, then re-crawl.", run))
register(Check("redirect_chain", "medium", "سلسلة تحويلات طويلة", "Long redirect chain",
               "الصفحة تمر بأكثر من تحويلين قبل الوصول للوجهة النهائية، ما يبطئ الزحف ويضعف الإشارات.",
               "The page passes through more than two redirects, slowing crawlers and diluting signals.",
               "حدّث الروابط لتشير مباشرة إلى الوجهة النهائية.",
               "Update links to point directly to the final destination.", run))
register(Check("redirect", "info", "تحويل", "Redirect",
               "الصفحة تحوّل إلى عنوان آخر.",
               "The page redirects to another URL.",
               "يفضل تحديث الروابط الداخلية لتشير للوجهة النهائية مباشرة.",
               "Prefer updating internal links to point directly to the final URL.", run))

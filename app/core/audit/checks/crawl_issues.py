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

register(Check("robots_missing", "low", "ملف robots.txt مفقود", "Missing robots.txt",
               "لم يُعثر على robots.txt سليم، فلا توجد إرشادات زحف معلنة للمحركات.",
               "No valid robots.txt found, so no crawl guidance is declared for search engines.",
               "أضف ملف robots.txt في الجذر يعلن خريطة الموقع وقواعد الزحف.",
               "Add a robots.txt at the root declaring the sitemap and crawl rules.", run))
register(Check("robots_unreachable", "medium", "تعذر قراءة robots.txt (مش متأكد من قواعد الزحف)", "robots.txt unreachable (crawl rules unknown)",
               "الملف رد بخطأ سيرفر (5xx) أو 429 أو فشل الاتصال، فمش قادرين نحدد قواعد الزحف. حسب RFC 9309 بند 2.3.1.4 الزاحف لازم يفترض منع كامل، فالموقع مش بيتزحف بدل ما يتزحف بالقواعد الغلط.",
               "The file returned a server error (5xx), 429, or a connection failure, so the crawl rules cannot be determined. Per RFC 9309 §2.3.1.4 the crawler must assume complete disallow, so the site is not crawled rather than crawled under the wrong rules.",
               "شغّل الفحص تاني لما السيرفر يستقر، وتأكد إن /robots.txt بيرد 200 من غير حماية تمنع الوصول.",
               "Re-run the check once the server is stable, and make sure /robots.txt returns 200 without access protection.", run))
register(Check("sitemap_missing", "medium", "خريطة موقع مفقودة", "Missing sitemap",
               "لم يُعثر على أي خريطة موقع (sitemap) صالحة، فيصعب على جوجل اكتشاف كل الصفحات.",
               "No valid XML sitemap was found, making it harder for Google to discover all pages.",
               "أنشئ sitemap.xml وأعلنه في robots.txt وأرسله في Search Console.",
               "Create a sitemap.xml, declare it in robots.txt, and submit it in Search Console.", run))
register(Check("sitemap_problem", "medium", "مشكلة في خريطة الموقع", "Sitemap problem",
               "خريطة الموقع المعلنة لا تعمل (خطأ في الجلب).",
               "A declared sitemap is not working (fetch error).",
               "تحقق أن رابط الخريطة يفتح بنجاح (200) وأصلحه أو حدّث الإعلان في robots.txt.",
               "Make sure the sitemap URL returns 200; fix it or update the declaration in robots.txt.", run))

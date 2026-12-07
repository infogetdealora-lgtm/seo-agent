"""Thin affiliate pages (knowledge base R281).

Google's spam policy names the pattern directly: a page that exists to send
paid clicks, carrying no original value, and duplicated across several sites.
The crawler already records which links on a page exist to attribute a click
(`extras["affiliate"]`), so this check answers the part one crawl can answer:

  * `affiliate_thin`         -- affiliate links on a page with almost no content.
  * `affiliate_thin_unknown` -- affiliate links, but the text could not be
                                measured (a JavaScript page, or no word count).
                                "Cannot tell", severity info.

What one crawl cannot see is the same page repeated on another domain: that
needs a second site's pages, so the rule stays partially covered rather than
being claimed as done.
"""
from ..base import register, Check

# Google's own thin-content line is around 200 words; an affiliate page needs
# to earn the click with more than a link list, so the bar here is higher.
THIN_AFFILIATE_WORDS = 300


def _sig(p):
    return (p.extras or {}).get("affiliate")


def run_thin(ctx):
    out = []
    for p in ctx.ok_pages:
        sig = _sig(p)
        if not isinstance(sig, dict) or not sig.get("count"):
            continue
        words = p.word_count or 0
        if words <= 0 or words >= THIN_AFFILIATE_WORDS:
            continue
        out.append({"check_id": "affiliate_thin", "severity": "medium",
                    "page_id": p.id,
                    "details": {"url": p.url, "affiliate_links": sig.get("count"),
                                "word_count": words,
                                "sample": sig.get("sample") or []}})
    return out


def run_unknown(ctx):
    out = []
    for p in ctx.ok_pages:
        sig = _sig(p)
        if not isinstance(sig, dict) or not sig.get("count"):
            continue
        if (p.word_count or 0) > 0:
            continue
        out.append({"check_id": "affiliate_thin_unknown", "severity": "info",
                    "page_id": p.id,
                    "details": {"url": p.url, "affiliate_links": sig.get("count"),
                                "reason": "no_word_count"}})
    return out


register(Check("affiliate_thin", "medium",
               "صفحة أفلييت رقيقة",
               "Thin affiliate page",
               "الصفحة تحتوي روابط توزّع عمولة (أفلييت/تتبع) ومحتواها الأصلي قليل جدًا، "
               "وهذه الحالة التي تسميها جوجل «صفحات أفلييت رقيقة» وتعتبرها تجربة بحث سيئة. "
               "المشكلة ليست في الأفلييت نفسه، بل في أن الصفحة لا تضيف شيئًا قبل أن تأخذ العمولة.",
               "The page carries affiliate or click-tracking links and almost no original content. "
               "Google names this pattern (thin affiliate pages) as a poor search experience: the problem is not the affiliate link, it is the page adding nothing before taking the commission.",
               "أضف قيمة أصلية قبل الروابط: مقارنة، تجربة استخدام، أسعار محدثة، صور من عندك — أو اجمع الصفحات الرقيقة في صفحة واحدة قوية.",
               "Add original value before the links (a comparison, hands-on notes, current prices, your own photos), or merge the thin pages into one strong page.",
               run_thin))

register(Check("affiliate_thin_unknown", "info",
               "لا يمكن تحديد إن كانت صفحة الأفلييت رقيقة",
               "Cannot tell whether the affiliate page is thin",
               "الصفحة تحتوي روابط أفلييت لكن عدد كلماتها غير متاح (صفحة تُرندَر بالجافاسكريبت أو النص لم يُقس)، "
               "فلا يمكن الحكم على قلة المحتوى من عدمها. الحالة هذه «لا يمكن التحديد»، وليست نقصًا.",
               "The page carries affiliate links but its word count is unavailable (a JavaScript-rendered page, or the text was never measured), "
               "so the thin-content judgement cannot be made. This is \"cannot tell\", not a missing item.",
               "أعد الفحص مع الرندر الكامل ليُقاس النص، وبعدها يصبح الحكم ممكنًا.",
               "Re-run the crawl with full rendering so the text can be measured, then the judgement becomes possible.",
               run_unknown))

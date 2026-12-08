"""The site refused the crawl.

The issue row is written by the crawler itself (app/core/crawler/crawl.py,
`refused_by_site`), because that is where the 403/429 arrives and where the run
stops. It is registered here so the issues page has a real title, explanation
and fix in both languages instead of a bare check id.
"""
from ..base import register, Check


def run(ctx):  # noqa: ARG001 - the row comes from the crawl, not from a check
    return []


register(Check("crawl_refused", "critical",
               "الموقع رفض الزحف", "The site refused the crawl",
               "الموقع رد على الزاحف بـ403 (ممنوع) أو 429 (طلبات كثيرة)، فالزحف وقف فورًا عند أول رد منهم. "
               "ده مش خطأ في موقعك: ده حماية الموقع (WAF) بتمنع أي عميل مش متصفح لما الطلبات تزيد. "
               "الحد الحالي للفحص معلن في إعدادات المشروع (عدد الصفحات ÷ مدة الفحص).",
               "The site answered the crawler with 403 (forbidden) or 429 (too many requests), so the crawl "
               "stopped at the first such answer. This is not a fault in your pages: it is the site's own "
               "protection (WAF) turning away a non-browser burst. The scan's pace is shown in the project "
               "settings (pages ÷ scan time).",
               "سيب الفحص على نفس السرعة أو أبطأ، وتأكد إن الـWAF بيسمح بعنوان الـUser-Agent بتاع الزاحف، "
               "وبعدها أعد الفحص. متزوّدش عدد الصفحات ولا تقلل مدة الفحص قبل ما تتأكد إن الموقع بيقبل.",
               "Keep the scan at this pace or slower, make sure the WAF allows the crawler's User-Agent, "
               "then scan again. Do not raise the page count or shorten the scan time until the site "
               "accepts the pace.", run))

"""Server response time, measured by the crawl itself.

Page.load_ms is the wall-clock time the crawler waited for the page's HTML
(fetch.py measures it with time.monotonic around the request), so this is a
server-response number, not a Lighthouse score. Core Web Vitals live in
core_web_vitals.py and need a PageSpeed result; this check needs nothing but
the crawl, so it always has data.

Every number shown to the user carries its limit with it (parent, 2026-12-08):
a row that says "slow" without the milliseconds and the threshold is not
actionable.
"""
from ..base import register, Check

# Google's published guidance is a good TTFB under 0.8s:
# https://web.dev/articles/ttfb
TTFB_GOOD_MS = 800
TTFB_SLOW_MS = 2000


def run(ctx):
    out = []
    for p in getattr(ctx, "ok_pages", []):
        ms = p.load_ms or 0
        if ms >= TTFB_SLOW_MS:
            sev, limit = "high", TTFB_SLOW_MS
        elif ms >= TTFB_GOOD_MS:
            sev, limit = "medium", TTFB_GOOD_MS
        else:
            continue
        out.append({"check_id": "slow_ttfb", "severity": sev, "page_id": p.id,
                    "details": {"url": p.url, "ms": ms, "limit_ms": limit}})
    return out


register(Check("slow_ttfb", "medium",
               "استجابة السيرفر بطيئة", "Slow server response",
               f"زمن استجابة السيرفر للصفحة أطول من الحد. الحد الآمن أقل من {TTFB_GOOD_MS} مللي ثانية، "
               f"وما فوق {TTFB_SLOW_MS} مللي ثانية يعتبر بطيئًا. الرقم المقاس والحد بيظهرا جنب كل صفحة.",
               f"The server took longer than the limit to answer. The safe limit is under {TTFB_GOOD_MS} ms, "
               f"and anything above {TTFB_SLOW_MS} ms counts as slow. The measured number and its limit are shown per page.",
               "قلل زمن استجابة السيرفر: كاش للصفحات، قاعدة بيانات أسرع، أو استضافة أقرب للزائر. "
               "اختبر بعد كل تغيير وقارن بالرقم القديم.",
               "Cut server response time: page caching, a faster database, or hosting closer to the visitor. "
               "Re-measure after each change and compare with the old number.", run))

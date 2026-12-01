from ..base import register, Check

SLOW_MS = 3000


def run(ctx):
    return [{"check_id": "slow_page", "severity": "medium", "page_id": p.id,
             "details": {"url": p.url, "load_ms": p.load_ms}}
            for p in ctx.ok_pages if (p.load_ms or 0) > SLOW_MS]


register(Check("slow_page", "medium", "صفحة بطيئة", "Slow page",
               "زمن التحميل تجاوز 3 ثوانٍ.", "Load time exceeded 3 seconds.",
               "حسّن الصور والتخزين المؤقت والاستضافة.", "Optimize images, caching and hosting.", run))

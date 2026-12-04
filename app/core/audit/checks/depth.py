"""B2: click depth. Pages more than 3 clicks from the home page are hard for
crawlers and visitors to reach (Ahrefs / Mangools). Depth is computed by BFS
over the crawled internal links; pages no link reaches are orphans (already a
separate check) and are not counted here."""
from collections import deque
from ..base import register, Check

MAX_DEPTH = 3


def _key(u):
    return (u or "").split("#")[0].rstrip("/")


def run(ctx):
    pages = {_key(p.url): p for p in ctx.ok_pages}
    home = _key(ctx.base_url)
    if home not in pages:
        return []
    depth = {home: 0}
    q = deque([home])
    while q:
        cur = q.popleft()
        for l in (pages[cur].internal_links or []):
            k = _key(l)
            if k in pages and k not in depth:
                depth[k] = depth[cur] + 1
                q.append(k)
    out = []
    for k, d in sorted(depth.items(), key=lambda kv: kv[0]):
        if d > MAX_DEPTH:
            p = pages[k]
            out.append({"check_id": "deep_page", "severity": "low", "page_id": p.id,
                        "details": {"url": p.url, "depth": d}})
    return out


register(Check("deep_page", "low", "صفحة بعيدة عن الرئيسية", "Page too deep",
               "تحتاج هذه الصفحة إلى أكثر من 3 نقرات من الصفحة الرئيسية، فيصعب على الزواحف والزوار الوصول إليها.",
               "This page needs more than 3 clicks from the home page, so crawlers and visitors reach it with difficulty.",
               "اربطها من الصفحة الرئيسية أو من صفحة تصنيف قريبة منها لتقصير المسار.",
               "Link to it from the home page or a nearby category page to shorten the path.", run))

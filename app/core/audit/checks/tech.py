"""Technical layer: how the site is served and crawled.

The three checks here were the measurable half of the technical rules that had
no check (item 3, 2026-12-06): R63 (crawl budget spent on parameter URLs),
R131 (meta tags Google ignores), R132 (robots vs googlebot).
"""
from urllib.parse import parse_qsl, urlsplit

from ..base import register, Check

SLOW_MS = 3000

# R63: parameters that only change how the same content is shown. Every one of
# them is another URL for the crawler to spend budget on.
WASTE_PARAMS = {
    "sessionid", "sid", "phpsessid", "jsessionid", "aspsessionid",
    "sort", "orderby", "order", "dir", "view", "layout", "filter",
    "gclid", "fbclid", "msclkid", "yclid", "ref", "referrer",
}
TRACKING_PREFIXES = ("utm_",)

# R131: names Google's own list does not support, so the tag does nothing but
# make the head longer. Kept short on purpose: only names that are documented
# as ignored, never a guess at a tag we simply do not know.
IGNORED_META = ("keywords", "revisit-after", "distribution", "rating",
                "expires", "cache-control", "set-cookie")


def _waste_params(url):
    """The parameter names on this URL that make a duplicate of a page."""
    query = urlsplit(url or "").query
    if not query:
        return []
    keys = [k.lower() for k, _v in parse_qsl(query, keep_blank_values=True)]
    waste = {k for k in keys if k in WASTE_PARAMS or k.startswith(TRACKING_PREFIXES)}
    waste |= {k for k in keys if keys.count(k) > 1}   # ?a=1&a=2 is a third URL
    return sorted(waste)


def run_param_urls(ctx):
    """R63: aggregate by parameter name, not per URL.

    One finding per parameter says what to fix; one per URL would bury the
    report under the same sentence a thousand times.
    """
    seen: dict[str, dict] = {}
    for p in ctx.all_pages:
        for url in [p.url] + list(p.internal_links or []):
            for key in _waste_params(url):
                row = seen.setdefault(key, {"param": key, "urls": 0,
                                            "example": url, "page_id": p.id})
                row["urls"] += 1
    return [{"check_id": "param_urls", "severity": "medium",
             "page_id": row["page_id"],
             "details": {"param": row["param"], "urls": row["urls"],
                         "example": row["example"]}}
            for _k, row in sorted(seen.items())]


def run_meta_unsupported(ctx):
    out = []
    for p in ctx.ok_pages:
        tags = [t for t in ((p.extras or {}).get("meta") or {}) if t in IGNORED_META]
        if tags:
            out.append({"check_id": "meta_unsupported", "severity": "low",
                        "page_id": p.id, "details": {"url": p.url,
                                                     "tags": sorted(tags)}})
    return out


def _indexing(value):
    v = (value or "").lower()
    if "noindex" in v or v.strip() == "none":
        return "noindex"
    if "index" in v:
        return "index"
    return ""


def run_robots_conflict(ctx):
    """R132: the two tags disagree, and Google follows the googlebot one."""
    out = []
    for p in ctx.ok_pages:
        meta = (p.extras or {}).get("meta") or {}
        robots = meta.get("robots") or p.robots_meta or ""
        googlebot = meta.get("googlebot") or ""
        a, b = _indexing(robots), _indexing(googlebot)
        if a and b and a != b:
            out.append({"check_id": "robots_meta_conflict", "severity": "medium",
                        "page_id": p.id,
                        "details": {"url": p.url, "robots": robots,
                                    "googlebot": googlebot,
                                    "google_follows": googlebot}})
    return out


# R85: paths a crawler needs to see the page as a user does. The CSS and JS of
# any framework land on one of these, and blocking them is the usual accident
# (a "block the clutter" robots rule that took the theme with it).
ASSET_PROBES = (
    "/wp-content/themes/site/style.css",
    "/wp-includes/js/jquery/jquery.min.js",
    "/static/css/main.css",
    "/static/js/app.js",
    "/assets/main.css",
    "/assets/app.js",
    "/css/style.css",
    "/js/app.js",
)


def run_css_js_blocked(ctx):
    """R85: robots.txt disallows the CSS or JS the page is rendered with."""
    text = (getattr(ctx, "robots_text", "") or "").strip()
    if not text:
        return []
    from app.core.geo import crawlers as _c
    groups = _c.parse_robots(text)
    rules, _explicit = _c.rules_for(groups, "Googlebot")
    blocked = [p for p in ASSET_PROBES if not _c.is_allowed(rules, p)]
    if not blocked:
        return []
    return [{"check_id": "css_js_blocked", "severity": "high", "page_id": None,
             "details": {"blocked": blocked, "robots": text[:4000]}}]


register(Check("css_js_blocked", "high", "robots.txt بيمنع CSS أو JS",
               "robots.txt blocks CSS or JS",
               "ملف robots.txt بيمنع زواحف البحث من قراءة ملفات التنسيق أو الجافاسكريبت، فجوجل بتشوف الصفحة من غير شكلها وبتحكم عليها ناقص — وده بيأثر على الفهم والترتيب (R85).",
               "robots.txt stops search crawlers from reading the stylesheets or scripts, so Google sees the page without them and judges it incomplete, which affects understanding and ranking (R85).",
               "افتح مسارات CSS وJS في robots.txt (مثل /wp-content/ و/static/)، وأغلق فقط الصفحات التي لا تحتاج زحفًا.",
               "Allow the CSS and JS paths in robots.txt (such as /wp-content/ and /static/) and block only the pages that do not need crawling.", run_css_js_blocked))


def run_image_sitemap(ctx):
    """R10: pages carry images, and the sitemaps declare none of them."""
    images = int(getattr(ctx, "sitemap_images", 0) or 0)
    if images:
        return []
    with_images = [p for p in ctx.ok_pages
                   if int(((p.extras or {}).get("images_total") or 0)) > 0]
    if not with_images:
        return []
    return [{"check_id": "image_sitemap_missing", "severity": "low",
             "page_id": with_images[0].id,
             "details": {"pages_with_images": len(with_images),
                         "example": with_images[0].url,
                         "sitemap_images": images}}]


register(Check("image_sitemap_missing", "low", "لا توجد مدخلات صور في خريطة الموقع",
               "No image entries in the sitemap",
               "الصفحات تحتوي صورًا وخريطة الموقع لا تضم أي مدخل صورة، فالصور التي لن يكتشفها جوجل من الروابط غير معلنة (R10).",
               "The pages carry images and the sitemap declares no image entries, so the images a crawler will not find by following links are undeclared (R10).",
               "أضف image:image وimage:loc لكل صورة مهمة في السايتماب، أو اربط الصور من صفحات المحتوى.",
               "Add image:image and image:loc for each image that matters to the sitemap, or link the images from the content pages.", run_image_sitemap))


def run_slow(ctx):
    return [{"check_id": "slow_page", "severity": "medium", "page_id": p.id,
             "details": {"url": p.url, "load_ms": p.load_ms}}
            for p in ctx.ok_pages if (p.load_ms or 0) > SLOW_MS]


register(Check("slow_page", "medium", "صفحة بطيئة", "Slow page",
               "زمن التحميل تجاوز 3 ثوانٍ.", "Load time exceeded 3 seconds.",
               "حسّن الصور والتخزين المؤقت والاستضافة.", "Optimize images, caching and hosting.", run_slow))

register(Check("param_urls", "medium", "بارامترات في الروابط تستهلك ميزانية الزحف",
               "URL parameters waste crawl budget",
               "الزحف بيدخل نفس المحتوى بأشكال كتير (ترتيب، فلتر، جلسة، تتبع)، فميزانية الزحف بتتصرف على نسخ مكررة والصفحات المهمة بتستنى (R63).",
               "The crawler meets the same content in many shapes (sorting, filters, sessions, tracking), so crawl budget goes to duplicates while the pages that matter wait (R63).",
               "وحّد الروابط على نسخة واحدة بـcanonical، وامنع البارامترات غير اللازمة في robots.txt، واستخدم أداة بارامترات URLs في Search Console.",
               "Point the links at one canonical URL, disallow the parameters you do not need in robots.txt, and use the URL Parameters tool in Search Console.", run_param_urls))

register(Check("meta_unsupported", "low", "وسوم ميتا جوجل بتتجاهلها", "Meta tags Google ignores",
               "الصفحة تحتوي وسوم ميتا غير مدعومة (مثل keywords وrevisit-after)، وجوجل تتجاهلها — فوجودها لا يساعد ولا يضر، لكنه يوهم بوجود إعداد شغال (R131).",
               "The page carries meta tags Google does not support (such as keywords and revisit-after). Google ignores them, so they neither help nor hurt, but they suggest a setting that is doing something (R131).",
               "اشيل الوسوم دي، وخلّي الوسوم المدعومة بس: description وrobots وgooglebot وviewport.",
               "Remove those tags and keep only the supported ones: description, robots, googlebot and viewport.", run_meta_unsupported))

register(Check("robots_meta_conflict", "medium", "تعارض بين robots وgooglebot",
               "robots and googlebot meta disagree",
               "الصفحة تقول لمحركات البحث شيئًا ولجوجل شيئًا آخر. وسم robots يسري على كل المحركات، وgooglebot لجوجل فقط، وجوجل تتبع وسم googlebot — فالتعارض بيخلي النتيجة عكس اللي صاحب الموقع فاكره (R132).",
               "The page tells search engines one thing and Google another. robots applies to every engine and googlebot to Google only, and Google follows the googlebot tag, so the conflict leaves the page in the state the owner did not intend (R132).",
               "خلّي الوسمين متفقين، أو استخدم robots لوحدها لو القرار لكل المحركات.",
               "Make the two tags agree, or use robots alone when the decision is for every engine.", run_robots_conflict))

from ..base import register, Check

# Page-shell types: they say "this is a page", not what the page is about.
# A page whose only JSON-LD is these still has no content schema.
_GENERIC_TYPES = {"WebSite", "WebPage", "BreadcrumbList", "Organization",
                  "ItemList", "SiteNavigationElement", "SearchAction",
                  "WebPageElement", "ProfilePage"}


def _types(items):
    """Every @type on the page, including members of an @graph wrapper."""
    found = []
    for it in items or []:
        if not isinstance(it, dict) or "__invalid__" in it:
            continue
        nodes = [it] + [g for g in (it.get("@graph") or []) if isinstance(g, dict)]
        for node in nodes:
            t = node.get("@type")
            if isinstance(t, str):
                if t.strip():
                    found.append(t.strip())
            elif isinstance(t, list):
                found += [x.strip() for x in t if isinstance(x, str) and x.strip()]
    return found


def run(ctx):
    out = []
    for p in ctx.ok_pages:
        sj = p.schema_json or {}
        if sj.get("valid") is False:
            out.append({"check_id": "schema_invalid", "severity": "medium",
                        "page_id": p.id, "details": {"url": p.url,
                        "snippet": (sj.get("items") or [{}])[:1]}})
    return out


def run_missing(ctx):
    out = []
    for p in ctx.ok_pages:
        if _types((p.schema_json or {}).get("items")):
            continue
        out.append({"check_id": "schema_missing", "severity": "high",
                    "page_id": p.id, "details": {"url": p.url}})
    return out


def run_generic(ctx):
    out = []
    for p in ctx.ok_pages:
        types = _types((p.schema_json or {}).get("items"))
        if not types or any(t not in _GENERIC_TYPES for t in types):
            continue
        out.append({"check_id": "schema_generic_only", "severity": "medium",
                    "page_id": p.id,
                    "details": {"url": p.url, "count": len(set(types)),
                                "snippet": ", ".join(sorted(set(types)))[:120]}})
    return out


register(Check("schema_invalid", "medium", "بيانات منظمة غير صالحة", "Invalid structured data",
               "تعذّرت قراءة JSON-LD (خطأ في الصيغة).", "A JSON-LD block fails to parse.",
               "راجع صيغة JSON-LD واختبرها بأداة جوجل.", "Fix the JSON-LD and test with Google's tool.", run))

register(Check("schema_missing", "high", "لا توجد بيانات منظمة", "No structured data at all",
               "لا تحتوي الصفحة على أي JSON-LD صالح، فلا تعرف جوجل نوع المحتوى (مقال، منتج، طبيب، أسئلة).",
               "The page has no valid JSON-LD, so Google cannot tell what the content is (article, product, physician, FAQ).",
               "أضف Schema مناسب لنوع الصفحة (Article أو Product أو FAQPage...) واختبره بأداة جوجل.",
               "Add schema that matches the page type (Article, Product, FAQPage...) and test it with Google's tool.",
               run_missing))

register(Check("schema_generic_only", "medium", "بيانات منظمة عامة فقط", "Generic schema only",
               "في الصفحة JSON-LD لكنه من أنواع عامة (WebSite أو WebPage أو BreadcrumbList) دون نوع يصف محتوى الصفحة نفسه.",
               "The page has JSON-LD, but only generic types (WebSite, WebPage, BreadcrumbList) with nothing describing the page's own content.",
               "أضف نوعًا مناسبًا للمحتوى فوق الأنواع العامة (Article للمقال، Product للمنتج، FAQPage للأسئلة، Physician للطبيب).",
               "Add a content type on top of the generic ones (Article for posts, Product for products, FAQPage for Q&A, Physician for a doctor page).",
               run_generic))

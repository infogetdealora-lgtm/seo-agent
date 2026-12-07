"""What the crawler served versus what the browser renders (knowledge base R49).

Google renders JavaScript, but not instantly and not perfectly: content that
only appears after the page's JS runs can be missed, and a page whose HTML is
empty on arrival is the case worth flagging. The crawler already measures both
documents (`extras["render"]`), so this check reads the gap between them.

Three outcomes, and the middle one matters most:
  * `js_content_only`   -- the served HTML was nearly empty and the rendered
                           page was not: the content lives only in JavaScript.
  * `js_render_unknown` -- the served HTML was nearly empty and rendering did
                           not happen (no browser, or the time budget ran out).
                           "Cannot tell", severity info.
  * nothing             -- the content was in the HTML all along.
"""
from ..base import register, Check

# Below this many words the served HTML carries no real content.
RAW_EMPTY_WORDS = 50
# A rendered page this much larger (and this long) means the JS added the page.
RENDERED_ENOUGH_WORDS = 120


def judge(raw_words, rendered_words, rendered) -> tuple[str | None, dict]:
    """Pure decision: (check_id|None, details)."""
    raw = int(raw_words or 0)
    done = int(rendered_words or 0)
    if raw >= RAW_EMPTY_WORDS:
        return None, {}
    if not rendered:
        return "js_render_unknown", {"raw_words": raw, "reason": "not_rendered"}
    if done >= RENDERED_ENOUGH_WORDS and done >= max(3 * raw, RAW_EMPTY_WORDS):
        return "js_content_only", {"raw_words": raw, "rendered_words": done}
    return None, {}


def run_content(ctx):
    out = []
    for p in ctx.ok_pages:
        sig = (p.extras or {}).get("render")
        if not isinstance(sig, dict):
            continue
        cid, details = judge(sig.get("raw_words"), sig.get("rendered_words"),
                             sig.get("rendered"))
        if cid != "js_content_only":
            continue
        out.append({"check_id": cid, "severity": "high", "page_id": p.id,
                    "details": dict(details, url=p.url)})
    return out


def run_unknown(ctx):
    out = []
    for p in ctx.ok_pages:
        sig = (p.extras or {}).get("render")
        if sig is None:
            # Crawled before this signal existed: we genuinely cannot tell.
            out.append({"check_id": "js_render_unknown", "severity": "info",
                        "page_id": p.id,
                        "details": {"url": p.url, "reason": "no_signal"}})
            continue
        if not isinstance(sig, dict):
            continue
        cid, details = judge(sig.get("raw_words"), sig.get("rendered_words"),
                             sig.get("rendered"))
        if cid != "js_render_unknown":
            continue
        out.append({"check_id": cid, "severity": "info", "page_id": p.id,
                    "details": dict(details, url=p.url)})
    return out


register(Check("js_content_only", "high",
               "محتوى الصفحة يُبنى بالجافاسكريبت فقط",
               "The page content only exists after JavaScript runs",
               "الـHTML الذي يُرجعه السيرفر شبه فارغ، والمحتوى كله يظهر بعد تشغيل الجافاسكريبت. "
               "جوجل تشغّل الجافاسكريبت لكن ليس كل الزواحف والمتصفحات تفعل ذلك، والمحتوى غير الموجود في HTML يتأخر في الفهرسة ويضيع على أدوات كثيرة.",
               "The HTML the server returns is nearly empty and the content appears only after JavaScript runs. "
               "Google does render JavaScript, but not every crawler or tool does, so content missing from the HTML is indexed late or missed.",
               "اعرض المحتوى الأساسي في HTML من السيرفر (SSR أو pre-render) وسيب الجافاسكريبت للتفاعل.",
               "Serve the main content in the HTML from the server (SSR or pre-render) and leave JavaScript for interaction.",
               run_content))

register(Check("js_render_unknown", "info",
               "لا يمكن تحديد إن كان المحتوى يُبنى بالجافاسكريبت",
               "Cannot tell whether the content needs JavaScript",
               "الـHTML الذي رجع شبه فارغ، والرندر الكامل لم يُنفَّذ (المتصفح غير متاح أو ميزانية الوقت انتهت)، "
               "فلا يمكن القول إن المحتوى ناقص فعلًا أو أنه فقط غير ظاهر للزاحف. الحالة هذه «لا يمكن التحديد»، وليست خطأ.",
               "The served HTML was nearly empty and full rendering did not run (no browser available, or the time budget ran out), "
               "so we cannot say whether the content is really missing or just invisible to the crawler. This is \"cannot tell\", not a fault.",
               "أعد الفحص مع تفعيل الرندر الكامل وبميزانية وقت أكبر، أو راجع الصفحة بنفسك.",
               "Re-run the crawl with full rendering and a larger time budget, or check the page yourself.",
               run_unknown))

"""Structured data vs the text a visitor can see (knowledge base R77).

A price, rating, review count or date that exists in JSON-LD and nowhere in the
page text is a manual-action risk: the markup promises something the page does
not say. The comparison itself happens during the crawl
(`app/core/schema_text.py`, stored in `extras["schema_text"]`), so this check
only turns the stored verdict into issues.

Two outcomes, kept apart on purpose:
  * `schema_text_mismatch`  -- the claim was compared and is not on the page.
  * `schema_text_unknown`   -- there was nothing to compare, or no readable
                               text to compare against. Severity info: this is
                               "cannot tell", never "missing".
"""
from ..base import register, Check

_FIELD_AR = {"price": "السعر", "rating": "التقييم", "count": "عدد المراجعات",
             "date": "التاريخ"}
_FIELD_EN = {"price": "price", "rating": "rating", "count": "review count",
             "date": "date"}


def run_mismatch(ctx):
    out = []
    for p in ctx.ok_pages:
        sig = (p.extras or {}).get("schema_text") or {}
        bad = sig.get("unmatched") or []
        if not bad:
            continue
        fields = sorted({c.get("field", "") for c in bad if isinstance(c, dict)})
        out.append({"check_id": "schema_text_mismatch", "severity": "high",
                    "page_id": p.id,
                    "details": {"url": p.url,
                                "fields": fields,
                                "claims": [{"field": c.get("field"),
                                            "value": c.get("value")}
                                           for c in bad[:6]],
                                "fields_ar": [_FIELD_AR.get(f, f) for f in fields],
                                "fields_en": [_FIELD_EN.get(f, f) for f in fields]}})
    return out


def run_unknown(ctx):
    out = []
    for p in ctx.ok_pages:
        sig = (p.extras or {}).get("schema_text")
        if sig is None:
            reason = "no_signal"          # crawled before this check existed
        else:
            reason = sig.get("unknown")
        if not reason:
            continue
        out.append({"check_id": "schema_text_unknown", "severity": "info",
                    "page_id": p.id,
                    "details": {"url": p.url, "reason": reason,
                                "claims": (sig or {}).get("claims", 0)}})
    return out


register(Check("schema_text_mismatch", "high",
               "البيانات المنظمة تقول شيئًا مخالفًا لما في الصفحة",
               "Structured data disagrees with the visible page",
               "قيمة في JSON-LD (سعر أو تقييم أو عدد مراجعات أو تاريخ) غير موجودة في النص الظاهر للزائر. "
               "جوجل بتطلب إن البيانات المنظمة تطابق المحتوى الظاهر، والاختلاف بيتقرأ كتضليل وبيعرّض الموقع لإجراء يدوي.",
               "A JSON-LD value (price, rating, review count or date) is not present in the text a visitor can read. "
               "Google requires structured data to match the visible content; a disagreement reads as misleading and risks a manual action.",
               "طابق القيمة في الماركب مع ما هو مكتوب فعليًا في الصفحة، أو اعرضها في النص إن كانت هي الصحيحة، أو أزلها من الماركب إن صارت قديمة.",
               "Make the markup value match what the page actually says: show it in the text if it is right, or remove it from the markup if it is stale.",
               run_mismatch))

register(Check("schema_text_unknown", "info",
               "لا يمكن مطابقة البيانات المنظمة بالنص",
               "Cannot compare structured data with the page text",
               "لا توجد قيم رقمية قابلة للمقارنة في الماركب، أو أن النص الذي وصل إليه الزاحف قليل جدًا (صفحة تُرندَر بالجافاسكريبت). "
               "الحالة هذه «لا يمكن التحديد»، وليست خطأ ولا نقصًا.",
               "There are no comparable numeric values in the markup, or the text the crawler could read is too thin (a JavaScript-rendered page). "
               "This is \"cannot tell\", not a fault and not a missing item.",
               "إذا كانت الصفحة تُرندَر بالجافاسكريبت، ففعّل الرندر الكامل وأعد الفحص لتصبح المقارنة ممكنة.",
               "If the page is JavaScript-rendered, enable full rendering and re-run the check so the comparison can happen.",
               run_unknown))

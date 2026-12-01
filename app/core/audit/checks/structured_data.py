from ..base import register, Check


def run(ctx):
    out = []
    for p in ctx.ok_pages:
        sj = p.schema_json or {}
        if sj.get("valid") is False:
            out.append({"check_id": "schema_invalid", "severity": "medium",
                        "page_id": p.id, "details": {"url": p.url,
                        "snippet": (sj.get("items") or [{}])[:1]}})
    return out


register(Check("schema_invalid", "medium", "بيانات منظمة غير صالحة", "Invalid structured data",
               "فيه JSON-LD مش بيتقرا (خطأ في الصيغة).", "A JSON-LD block fails to parse.",
               "راجع صيغة الـ JSON-LD واختبرها بأداة جوجل.", "Fix the JSON-LD and test with Google's tool.", run))

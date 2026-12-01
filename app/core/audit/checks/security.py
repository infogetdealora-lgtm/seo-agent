from ..base import register, Check


def run(ctx):
    return [{"check_id": "mixed_content", "severity": "high", "page_id": p.id,
             "details": {"url": p.url}}
            for p in ctx.ok_pages if (p.schema_json or {}).get("mixed_content")]


register(Check("mixed_content", "high", "محتوى مختلط HTTP/HTTPS", "Mixed content",
               "الصفحة HTTPS لكن بتحمّل موارد HTTP غير آمنة.",
               "An HTTPS page loads insecure HTTP resources.",
               "حوّل كل روابط الموارد لـ HTTPS.", "Serve all resources over HTTPS.", run))

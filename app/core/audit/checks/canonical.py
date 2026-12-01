from ..base import register, Check


def run(ctx):
    out = []
    for p in ctx.ok_pages:
        if not p.canonical:
            out.append({"check_id": "canonical_missing", "severity": "low",
                        "page_id": p.id, "details": {"url": p.url}})
        else:
            c = p.canonical.rstrip("/")
            if c != p.url.rstrip("/") and c != (p.final_url or "").rstrip("/"):
                other = next((x for x in ctx.ok_pages
                              if x.url.rstrip("/") == c), None)
                if other and other.canonical and other.canonical.rstrip("/") != c:
                    out.append({"check_id": "canonical_conflict", "severity": "high",
                                "page_id": p.id,
                                "details": {"url": p.url, "canonical": p.canonical,
                                            "target_declares": other.canonical}})
    return out


register(Check("canonical_missing", "low", "Canonical مفقود", "Missing canonical",
               "لا يوجد رابط canonical معلن.", "No canonical link declared.",
               "أضف canonical ذاتي على الأقل.", "Add at least a self-referencing canonical.", run))
register(Check("canonical_conflict", "high", "تعارض Canonical", "Canonical conflict",
               "الصفحة تشير إلى canonical بينما يشير الهدف إلى موضع آخر.", "Page points to a canonical that points elsewhere.",
               "وحّد إشارات الـ canonical.", "Make canonical signals consistent.", run))

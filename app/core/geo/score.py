"""One GEO score over the pillars this audit can actually measure (R139).

GEO-16 (Kumar & Palkhouski) converts measurable page features into banded
pillar scores and a normalized score. Building the full 16 would mean inventing
the pillars this corpus does not carry, so this module scores only the pillars
that map to checks we already run, and reports the rest as **not measured** -
never as zero. A pillar with no measurement is missing evidence, not a defect.

Pure: takes the set of checks that ran and the set that failed, returns data.
No database, no network, no browser.
"""
from __future__ import annotations

# pillar id, Arabic title, weight, and the checks that measure it.
# A check appears in exactly one pillar: double counting one defect would make
# the total move twice for the same problem.
PILLARS = [
    ("answer_first", "بنية الجواب الأول", 15, [
        ("cit_no_direct_answer", 8), ("cit_no_question_headings", 7)]),
    ("entity", "الكيان والبيانات المنظمة", 15, [
        ("schema_missing", 6), ("schema_invalid", 4),
        ("schema_text_mismatch", 5)]),
    ("trust", "إشارات الثقة", 15, [
        ("trust_about_missing", 4), ("trust_contact_missing", 4),
        ("trust_author_missing", 4), ("trust_date_missing", 3)]),
    ("evidence", "الأدلة والأرقام", 10, [
        ("cit_no_evidence", 6), ("cit_no_update_date", 4)]),
    ("readability", "شكل النص", 10, [
        ("cit_long_paragraphs", 5), ("thin_page", 5)]),
    ("access", "الوصول للزواحف", 10, [
        ("robots_unreachable", 3), ("robots_missing", 3),
        ("sitemap_missing", 4)]),
    ("performance", "الأداء", 10, [
        ("cwv_lcp_slow", 4), ("cwv_inp_slow", 3), ("cwv_cls_high", 3)]),
    ("accessibility", "الوصولية", 10, [
        ("vis_focus_missing", 4), ("vis_link_purpose", 3),
        ("vis_touch_small", 3)]),
    ("originality", "الأصالة", 5, [
        ("duplicate_content", 3), ("near_duplicate", 2), ("affiliate_thin", 2)]),
]

# The GEO-16 pillars with no check behind them yet. Named so the report can say
# what the score does not cover instead of implying a clean bill of health.
UNMEASURED = [
    "الاستشهاد بالمصادر الخارجية (citation density)",
    "عمق التغطية للموضوع (topical depth)",
    "حداثة المحتوى مقابل تاريخ التعديل",
    "تعدد الوسائط الأصلية (صور/فيديو من إنتاج الموقع)",
    "الاتساق عبر الصفحات (consistency)",
    "الإشارات خارج الموقع (mentions and links)",
    "تنوع صيغ الإجابة (جداول وقوائم ومقارنات)",
]


# The same seven, as ids: the report and the dashboard name them in the page's
# own language instead of carrying Arabic strings into an English UI.
UNMEASURED_KEYS = [
    "citation_density",
    "topical_depth",
    "freshness",
    "original_media",
    "consistency",
    "offsite_mentions",
    "answer_formats",
]


def _band(score: float) -> str:
    if score >= 80:
        return "قوي"
    if score >= 60:
        return "متوسط"
    if score >= 40:
        return "ضعيف"
    return "حرج"


def score(run_checks, failed_checks) -> dict:
    """Compute the unified score.

    `run_checks` are the check ids the audit actually executed: a pillar whose
    checks never ran is not measured, and cannot pull the score down or up.
    `failed_checks` are the ones that produced a finding.
    """
    ran = {str(c) for c in (run_checks or [])}
    failed = {str(c) for c in (failed_checks or [])}
    pillars = []
    total_weight = 0
    weighted = 0.0
    for pid, title, weight, checks in PILLARS:
        ids = [cid for cid, _ in checks]
        if not (set(ids) & ran):
            pillars.append({"id": pid, "title": title, "weight": weight,
                            "measured": False, "score": None, "band": None,
                            "failed": []})
            continue
        penalty = 0
        hits = []
        for cid, points in checks:
            if cid in failed:
                penalty += points
                hits.append(cid)
        value = max(0, 100 - penalty)
        total_weight += weight
        weighted += value * weight
        pillars.append({"id": pid, "title": title, "weight": weight,
                        "measured": True, "score": value, "band": _band(value),
                        "failed": hits})
    if not total_weight:
        return {"score": None, "band": None, "coverage": 0.0,
                "pillars": pillars, "unmeasured_pillars": UNMEASURED,
                "unmeasured_keys": UNMEASURED_KEYS,
                "note_ar": "لم يُنفَّذ أي فحص، فالدرجة غير متاحة — وليست صفرًا."}
    value = round(weighted / total_weight, 1)
    measured = [p for p in pillars if p["measured"]]
    return {
        "score": value,
        "band": _band(value),
        "coverage": round(len(measured) / len(PILLARS), 2),
        "pillars": pillars,
        "unmeasured_pillars": UNMEASURED,
        "unmeasured_keys": UNMEASURED_KEYS,
        "note_ar": ("الدرجة محسوبة على الركائز المقاسة فقط (وزن كل ركيزة معاد توزيعه)، "
                    "والركائز التي لا فحص لها تُسجَّل «غير مقاسة» وليست صفرًا."),
    }

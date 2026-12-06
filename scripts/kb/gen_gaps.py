# -*- coding: utf-8 -*-
"""Executive gap summary: what the corpus says is missing, ranked, one page.

    python3 scripts/kb/gen_gaps.py [--corpus ...] [--out ...]

The ranking is judgement, not data: the corpus knows which rules have no check
(ناقصة) or only a partial one (جزئية), and this file adds the two things a
reader needs to act on it, the effect on ranking and the rough effort. Both are
kept in one table here so they can be argued with in one place.
"""
from __future__ import annotations

import argparse
import collections
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

LAYER_AR = {
    "technical": "تقني/زحف", "content": "محتوى", "links": "روابط ومسارات",
    "structured": "بيانات منظمة", "trust": "ثقة وكيان (E-E-A-T)",
    "performance": "أداء", "accessibility": "وصولية",
    "aeo": "AEO / محركات الإجابة", "geo": "GEO / محركات توليدية",
}

# id, gap, effect, required check, effort
GAPS = [
    ("R99", "طبقة الثقة كاملة (E-E-A-T / About / السمعة)",
     "عالية: الثقة بتحدد تقييم الجودة في YMYL، وأي محتوى مالي أو صحي من غيرها بيقع",
     "توسيع trust_* الموجودة: كشف صفحة السمعة والجوائز والشهادات", "M"),
    ("R235", "الدقة والتوافق مع الإجماع العلمي في المحتوى المعلوماتي",
     "عالية: صفحات YMYL الغلط بتضر الترتيب والسمعة مع بعض",
     "فحص ادعاءات مقابل مصادر (citation audit) — محتاج LLM + مصادر", "L"),
    ("R257", "الوصولية: التركيز والغرض ومساحة اللمس (WCAG 2.4.7 / 2.4.4 / 2.5.8)",
     "متوسطة: إشارة جودة، ومتطلب قانوني في أسواق كتير",
     "فحص جديد على الرندر: مؤشر تركيز ظاهر، نص رابط وصفي، مساحة 24×24", "M"),
    ("R263", "الوصولية الجديدة في WCAG 2.2 (الإدخال المتكرر، المصادقة، السحب)",
     "منخفضة للترتيب، عالية للامتثال (EN 301 549 وADA)",
     "فحص نماذج: هل الحقل متكرر؟ وهل فيه بديل للنقر عن السحب؟", "M"),
    ("R271", "hreflang وx-default والسايتماب متعدد اللغات",
     "عالية للمواقع متعددة اللغات: النسخ الغلط بتاكل الترتيب",
     "توسيع فحص hreflang: x-default موجود، وتماثل الإشارات، ومدخلات السايتماب", "S"),
    ("R49", "رندر الجافاسكريبت: المحتوى الأساسي مش في HTML الخام",
     "عالية: الصفحة ممكن تتفهرس فاضية",
     "فحص مقارنة HTML الخام بالرندر (js_rendered موجود كعلم فقط)", "M"),
    ("R77", "مطابقة البيانات المنظمة للمحتوى الظاهر",
     "عالية: ماركب مش مطابق = خطر إجراء يدوي",
     "فحص مطابقة حقول السكيما (السعر/التقييم/التاريخ) بالنص الظاهر", "M"),
    ("R204", "عمق بيانات الكيان (Organization / LocalBusiness)",
     "متوسطة-عالية: بتحدد اللوحة المعرفية واسم الموقع ومصدر الثقة عند محركات الإجابة",
     "توسيع trust_entity_incomplete ليشمل logo وsameAs وaddress كاملة", "S"),
    ("R281", "الأفلييت الرقيق والمحتوى المكرر عبر النطاقات",
     "متوسطة: بيضرب الثقة والمحتوى في نفس الوقت",
     "فحص تشابه عبر النطاقات + كشف صفحات الأفلييت (شبه مكرر موجود)", "M"),
    ("R166", "الخبرة من الدرجة الأولى (first-hand) في المحتوى",
     "متوسطة: بتفرق في المراجعات والمنتجات",
     "فحص إشارات تجربة: صور أصلية، فيديو، أرقام مقاسة", "L"),
    ("R139", "درجة GEO موحدة (GEO-16)",
     "متوسطة: بتجمع 16 ركيزة في رقم واحد قابل للمتابعة",
     "تجميع الفحوص الموجودة في درجة واحدة موزونة", "M"),
    ("R53", "دقة تحليل robots.txt على RFC 9309",
     "متوسطة: قراءة غلط للـrobots بتقول «محجوب» وهو مش محجوب",
     "اختبارات RFC على geo.crawlers (أطول تطابق + دمج المجموعات)", "S"),
]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--corpus", default=str(ROOT / "docs" / "knowledge-base" / "rules.json"))
    ap.add_argument("--out", default=str(ROOT / "docs" / "knowledge-base" / "gaps-executive-ar.md"))
    args = ap.parse_args()

    data = json.loads(Path(args.corpus).read_text(encoding="utf-8"))
    rules = data["rules"]
    by_id = {r["id"]: r for r in rules}
    open_gaps = [r for r in rules if r["status"] in ("ناقصة", "جزئية")]
    by_layer = collections.Counter(r["layer"] for r in open_gaps)
    missing = sum(1 for r in open_gaps if r["status"] == "ناقصة")
    partial = len(open_gaps) - missing
    total = len(rules)
    covered = sum(1 for r in rules if r["status"] == "مغطاة")

    md = []
    A = md.append
    A("# ظهور: ملخص تنفيذي للفجوات\n")
    A(f"**الكوربس:** {total} قاعدة من {len(data['sources'])} مصدر · **مغطاة بفحص:** {covered} "
      f"({round(100 * covered / total)}%) · **جزئية:** {partial} · **ناقصة:** {missing}\n")
    A("كل قاعدة في الكوربس مربوطة بمصدر رسمي باقتباس حرفي متحقَّق. «ناقصة» يعني مفيش فحص "
      "بيقيسها، و«جزئية» يعني فيه فحص بيغطي جزء منها بس.\n")
    A("## الترتيب التنفيذي\n")
    A("| # | الفجوة | الأثر على الترتيب | الفحص المطلوب | الجهد |")
    A("|---|---|---|---|---|")
    for i, (rid, gap, effect, check, effort) in enumerate(GAPS, 1):
        rule = by_id.get(rid)
        status = rule["status"] if rule else "?"
        A(f"| {i} | **{rid}** — {gap} ({status}) | {effect} | {check} | {effort} |")
    A("")
    A("**الجهد:** S = يوم أو أقل · M = من يوم لثلاثة · L = أسبوع أو أكتر.\n")
    A("## التوزيع على الطبقات\n")
    A("| الطبقة | قواعد مفتوحة | من إجمالي الطبقة |")
    A("|---|---|---|")
    layer_total = collections.Counter(r["layer"] for r in rules)
    for layer, count in by_layer.most_common():
        A(f"| {LAYER_AR.get(layer, layer)} | {count} | {layer_total[layer]} |")
    A("")
    A("## ملاحظة منهجية\n")
    A("- الأثر والجهد تقدير اجتهادي قابل للنقاش، ومرتَّب على أساسه. الحالة (ناقصة/جزئية) "
      "مقروءة من الكوربس نفسه، مش من التقدير.")
    A("- الفحوص اللي بتتوسع (trust_*, schema_*, hreflang_*) بتكلف أقل من الفحوص الجديدة، "
      "لأن قراءة الصفحة والإشارات موجودة بالفعل وقت الزحف.")
    A("")
    Path(args.out).write_text("\n".join(md) + "\n", encoding="utf-8")
    print(f"wrote {args.out}: {len(GAPS)} ranked gaps, {missing} missing, {partial} partial, "
          f"coverage {round(100 * covered / total)}%")


if __name__ == "__main__":
    main()

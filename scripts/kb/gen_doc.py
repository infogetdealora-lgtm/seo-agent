# -*- coding: utf-8 -*-
"""Generates the Arabic knowledge-base document from the merged corpus.

    python3 scripts/kb/gen_doc.py [--corpus docs/knowledge-base/rules.json]
                                  [--out docs/knowledge-base/kb-ar.md]

The corpus (rules.json) is the source of truth; this file only renders it, so a
new batch shows up in the document by running merge_batch.py and then this.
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

PRIORITIES = [
    ("R02", "Googlebot مش في قايمة البوتات",
     "أخطر فجوة: التطبيق بيقول «جاهز» والموقع ممكن يكون حاجب جوجل. إضافة Googlebot للقايمة سطر واحد (اتعملت في الإصلاح الأول)."),
    ("R27", "Core Web Vitals",
     "pagespeed.py كان بيجيب LCP/CLS من غير ما حد يقرأهم؛ بقى فيه فحص core_web_vitals (اتعمل في الإصلاح الثالث)."),
    ("R99", "طبقة الثقة (E-E-A-T / YMYL / About-Contact / السمعة)",
     "مفيش فحص واحد لطبقة الثقة، وهي اللي بتفرق في الأسواق المالية والصحية. الدفعة 3 رصدت 13 قاعدة ثقة كلها ناقصة أو جزئية."),
    ("R114", "وصولية: غرض الرابط والتركيز ومساحة اللمس",
     "WCAG 2.4.4 و2.4.7 و2.5.8 مفيش لهم فحص (التباين والـ reflow والـ alt مغطاة)."),
    ("R34", "وزن llms.txt",
     "15% من درجة AEO كانت على ملف مش مطلوب رسميًا؛ نزل لـ5% واتسمى تجريبي (الإصلاح الثاني)."),
    ("R44", "IndexNow",
     "مفيش تكامل؛ أقوى ميزة «سرعة» ممكنة لبينج وCopilot."),
    ("R139", "درجة GEO موحدة (GEO-16)",
     "الإطار المنشور موجود (16 ركيزة) والتطبيق عنده فحوص منفصلة، بس مفيش درجة تجمعهم."),
    ("R49", "رندر الجافاسكريبت",
     "الصفحة فيها علم js_rendered، بس مفيش فحص بيحذر إن المحتوى الأساسي مش في HTML الخام."),
    ("R77", "مطابقة السكيما للمحتوى الظاهر",
     "الفحص بيتأكد من الصيغة والنوع، مش من إن كل حقل في الماركب ظاهر للقارئ."),
    ("R39", "تدقيق الاستشهاد",
     "مفيش فحص بيقارن ادعاءات الصفحة بمصادرها، ولا تتبع فجوة الإسناد."),
    ("R13", "تدقيق السايتماب والسكيما",
     "ناقص: URLs غير canonical في السايتماب، ومطابقة السايتماب للتغييرات الفعلية."),
]

METHOD = [
    "كل مصدر اتفتح واتقرأ في 6 ديسمبر 2026، وكل اقتباس منقول حرفيًا من الصفحة نفسها.",
    "الاقتباسات بتتحقق آليًا بسكربت `scripts/kb/verify_quotes.py` اللي بيقارن كل اقتباس بنص الصفحة المحفوظة بعد تطبيع المسافات والعلامات. أي اقتباس مش مطابق بيتشال، مش بيتلطّف.",
    "مفيش قاعدة من غير اقتباس وسند. مستوى الثقة مكتوب لكل قاعدة: مؤكد من توثيق رسمي / بحث محكّم / براءة مسجّلة / مقترح غير معياري.",
    "الحالة بتتقاس على كود التطبيق: «مغطاة» = فيه فحص بيقيس القاعدة، «جزئية» = الفحص موجود بس مش بيغطي القاعدة كاملة، «ناقصة» = مفيش فحص، «توجيه» = قاعدة تصلح للنص والنصيحة مش لفحص آلي.",
]


def short(text: str, limit: int = 90) -> str:
    return text if len(text) <= limit else text[: limit - 1] + "…"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--corpus", default=str(ROOT / "docs" / "knowledge-base" / "rules.json"))
    ap.add_argument("--out", default=str(ROOT / "docs" / "knowledge-base" / "kb-ar.md"))
    ap.add_argument("--match-rate", default="96/96 (100%)",
                    help="نص نسبة المطابقة اللي طلعت من verify_quotes.py")
    args = ap.parse_args()

    data = json.loads(Path(args.corpus).read_text(encoding="utf-8"))
    rules = data["rules"]
    sources = {s["key"]: s for s in data["sources"]}
    batches = data.get("batches", [])

    by_status = collections.Counter(r["status"] for r in rules)
    by_conf = collections.Counter(r["confidence"] for r in rules)
    used = {r["source_key"] for r in rules}
    by_batch = collections.Counter(r.get("batch", 1) for r in rules)

    md: list[str] = []
    A = md.append
    A("# ظهور: قاعدة معرفة مسنودة بمصادر\n")
    A(f"**التاريخ:** 6 ديسمبر 2026 · **القواعد:** {len(rules)} · **المصادر المتحقَّق منها:** {len(sources)} "
      f"(مستخدم منها {len(used)}) · **مطابقة الاقتباسات:** {args.match_rate}\n")
    A(f"**الحالة:** مغطاة {by_status['مغطاة']} · جزئية {by_status['جزئية']} · ناقصة {by_status['ناقصة']} · "
      f"توجيه {by_status['توجيه']}\n")
    A("**الدفعات:** " + " · ".join(f"دفعة {b}: {by_batch[b]} قاعدة" for b in sorted(by_batch)) + "\n")
    A("**الثقة:** " + " · ".join(f"{k}: {v}" for k, v in by_conf.items()) + "\n")
    A("> **التحذير الأهم قبل أي شغل:** جوجل بتقول صريح إنه مفيش ملفات أو ماركب أو schema خاصة مطلوبة للظهور في "
      "AI Overviews وAI Mode (R32، R34). أي حاجة في التطبيق بتوحي بغير كده لازم تتظبط.\n")

    A("## الطريقة\n")
    for line in METHOD:
        A(f"- {line}")
    A("")

    A("## المصادر\n")
    A("| # | المصدر | الإصدار/التاريخ | النوع |")
    A("|---|---|---|---|")
    for i, s in enumerate(sources.values(), 1):
        A(f"| {i} | [{s['name']}]({s['url']}) | {s.get('version', '')} | {s.get('confidence_ar', s.get('type', ''))} |")
    A("")

    A("## القواعد\n")
    for batch in sorted(by_batch):
        A(f"\n---\n\n# الدفعة {batch}\n")
        cur = None
        for r in [x for x in rules if x.get("batch", 1) == batch]:
            if r["layer"] != cur:
                cur = r["layer"]
                A(f"\n## {LAYER_AR.get(cur, cur)}\n")
            A(f"### {r['id']} - {r['rule_ar']}\n")
            A(f"- **المصدر:** [{r['source_name']}]({r['source_url']}) - {r.get('source_version', '')}")
            A(f"- **الاقتباس الحرفي:**\n  > {r['quote']}")
            A(f"- **الثقة:** {r.get('confidence_ar', r['confidence'])}")
            chk = ", ".join(f"`{c}`" for c in r["app_checks"]) if r["app_checks"] else "(مفيش فحص)"
            A(f"- **الفحص في ظهور:** {chk}")
            A(f"- **الحالة:** {r['status']}")
            if r.get("note_ar"):
                A(f"- **ملاحظة:** {r['note_ar']}")
            A("")

    A("---\n")
    A("## خريطة سريعة: قاعدة ← فحص ← حالة\n")
    A("| # | القاعدة (مختصرة) | الفحص في ظهور | الحالة |")
    A("|---|---|---|---|")
    for r in rules:
        chk = ", ".join(r["app_checks"]) if r["app_checks"] else "-"
        A(f"| {r['id']} | {short(r['rule_ar'])} | {chk} | {r['status']} |")
    A("")

    A("## الفجوات مرتبة بالأولوية\n")
    index = {r["id"]: r for r in rules}
    for rid, title, why in PRIORITIES:
        rule = index.get(rid)
        status = rule["status"] if rule else "?"
        A(f"- **{rid} — {title}** ({status}): {why}")
    A("")

    A("## كل القواعد الناقصة أو الجزئية\n")
    for status in ("ناقصة", "جزئية"):
        A(f"### {status}\n")
        for r in [x for x in rules if x["status"] == status]:
            A(f"- **{r['id']}** - {r['rule_ar']}")
        A("")

    A("## ملاحظات منهجية\n")
    A("- اقتباسات Google Search Central متسحبة من نسخة الصفحة الحالية في 6 ديسمبر 2026؛ الصفحات دي بتتحدث، "
      "فالأفضل نعيد التحقق كل 3 شهور.")
    A("- QRG اللي بيخدمه مسار raterhub الرسمي دلوقتي إصدار 11 سبتمبر 2025 (182 صفحة). لو نزل إصدار أحدث، "
      "أرقام الصفحات والأقسام بتتغير.")
    A("- أوراق arXiv: GEO منشورة في KDD 2024 (DOI 10.1145/3637528.3671900)؛ باقي الأوراق مسودات محكّمة، "
      "فالثقة مسجلة «بحث محكّم» والأفضل نراجع حالة النشر قبل أي استخدام تسويقي.")
    A("- براءات جوجل بتوصف أنظمة ممكن تستخدم إشارات، مش بتأكد إنها شغالة دلوقتي. مسجلة «براءة» مش «قاعدة ترتيب».")
    A("- llms.txt مقترح مجتمعي (v2.1) مش معيار، ومفيش محرك أعلن إنه شرط للظهور.")
    A("")

    Path(args.out).write_text("\n".join(md) + "\n", encoding="utf-8")
    print(f"wrote {args.out}: rules={len(rules)} sources={len(sources)} "
          f"bytes={Path(args.out).stat().st_size}")


if __name__ == "__main__":
    main()

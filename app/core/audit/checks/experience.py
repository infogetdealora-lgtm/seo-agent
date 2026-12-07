"""First-hand experience signals (knowledge base R166).

The experience leg of E-E-A-T is the one a page can show rather than claim:
a video, measured numbers, or wording that says the writer actually used the
thing. What one crawl cannot judge is whether a photo is the site's own or a
stock image, so that question is not answered here at all.

  * `experience_signals_missing` -- a content page with none of the signals.
  * `experience_unknown`         -- too little text to judge honestly.
"""
from ..base import register, Check

MIN_WORDS = 300


def _sig(p):
    return (p.extras or {}).get("experience")


def _has_any(sig):
    return bool(sig.get("video") or sig.get("stats") or sig.get("first_person"))


def run_missing(ctx):
    out = []
    for p in ctx.ok_pages:
        sig = _sig(p)
        if not isinstance(sig, dict) or _has_any(sig):
            continue
        if (p.word_count or 0) < MIN_WORDS:
            continue          # short pages are judged by the unknown branch
        out.append({"check_id": "experience_signals_missing", "severity": "low",
                    "page_id": p.id,
                    "details": {"url": p.url, "word_count": p.word_count}})
    return out


def run_unknown(ctx):
    out = []
    for p in ctx.ok_pages:
        sig = _sig(p)
        if not isinstance(sig, dict):
            continue
        if _has_any(sig):
            continue
        if (p.word_count or 0) >= MIN_WORDS:
            continue
        out.append({"check_id": "experience_unknown", "severity": "info",
                    "page_id": p.id,
                    "details": {"url": p.url, "word_count": p.word_count or 0,
                                "reason": "text_too_short"}})
    return out


register(Check("experience_signals_missing", "low",
               "لا توجد إشارة خبرة من الدرجة الأولى",
               "No first-hand experience signals",
               "الصفحة لا تحتوي فيديو، ولا أرقامًا مقاسة، ولا صياغة تقول إن الكاتب جرّب بنفسه. "
               "الخبرة (Experience) أول حرف في E-E-A-T، وأسهل طريقة تبان إنك تجيب دليل من الاستخدام "
               "بدل ما تصف المنتج من الكتالوج.",
               "The page has no video, no measured numbers, and no wording that says the writer used the thing. "
               "Experience is the first E in E-E-A-T, and the easiest way to show it is evidence from use instead of a catalogue description.",
               "أضف تجربة حقيقية: صور أو فيديو من عندك، وأرقامًا قستها بنفسك (وزن، مدة، سعر بعد شهر)، وجملة تقول ما استخدمته والمدة.",
               "Add a real test: your own photos or video, numbers you measured (weight, duration, price after a month), and a line saying what you used and for how long.",
               run_missing))

register(Check("experience_unknown", "info",
               "لا يمكن تحديد إشارات الخبرة",
               "Cannot tell whether experience signals exist",
               "النص قصير جدًا (أقل من 300 كلمة) للحكم على وجود إشارة خبرة من عدمه. "
               "الحالة هذه «لا يمكن التحديد»، وليست نقصًا.",
               "The text is too short (under 300 words) to judge whether an experience signal is present. "
               "This is \"cannot tell\", not a missing item.",
               "إذا كانت الصفحة صفحة محتوى حقيقية، فوسّع النص؛ وإن كانت صفحة تصنيف أو قائمة، فلا شيء يحتاج إصلاحًا.",
               "If this is a real content page, expand it; if it is a category or list page, there is nothing to fix.",
               run_unknown))

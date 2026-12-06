"""Core Web Vitals checks (knowledge base R27/R28).

The audit judged speed by wall-clock fetch time (`slow_page`, 3s), which is
not what Google measures. These checks read the stored Google PageSpeed
Insights result for the project and compare it with the published thresholds:

    LCP <= 2.5s, INP <= 200ms, CLS <= 0.1
    https://web.dev/articles/vitals

"When there is no PageSpeed result the audit says so (`cwv_not_measured`)
instead of reporting a silent pass: a check that never ran must not look like
a check that found nothing.
"""
from ..base import register, Check

LCP_MAX_MS = 2500
INP_MAX_MS = 200
CLS_MAX = 0.1


def _num(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def payload_from_row(row) -> dict:
    """One stored PageSpeedResult row -> the shape the checks read.

    Lab values come from the Lighthouse run; field values from CrUX, when the
    URL has enough traffic for real-user data. CrUX reports the CLS percentile
    multiplied by 100, so it is normalised back to the 0-1 scale here.
    """
    metrics = row.metrics or {}
    field = row.field_data or {}
    fmetrics = (field.get("metrics") or {}) if isinstance(field, dict) else {}

    def lab(key):
        return _num((metrics.get(key) or {}).get("value"))

    def fld(key):
        return _num((fmetrics.get(key) or {}).get("percentile"))

    cls_field = fld("CUMULATIVE_LAYOUT_SHIFT_SCORE")
    if cls_field is not None and cls_field > 5:
        cls_field = cls_field / 100.0
    return {
        "url": row.url,
        "strategy": row.strategy,
        "measured_at": row.finished_at.isoformat() if row.finished_at else None,
        "lab": {"lcp_ms": lab("lcp"), "cls": lab("cls"), "tbt_ms": lab("tbt")},
        "field": {"lcp_ms": fld("LARGEST_CONTENTFUL_PAINT_MS"),
                  "cls": cls_field,
                  "inp_ms": fld("INTERACTION_TO_NEXT_PAINT")},
    }


def verdicts(pagespeed: dict) -> list:
    """[(metric, value, limit, where)] for every metric past its threshold.

    Real-user (field) values win where they exist: the Core Web Vitals ranking
    signal is built from them, not from the lab run. The Lighthouse value is
    the fallback for sites too small to have CrUX data.
    """
    out = []
    if not pagespeed:
        return out
    lab = pagespeed.get("lab") or {}
    field = pagespeed.get("field") or {}

    lcp = _num(field.get("lcp_ms"))
    where = "field"
    if lcp is None:
        lcp, where = _num(lab.get("lcp_ms")), "lab"
    if lcp is not None and lcp > LCP_MAX_MS:
        out.append(("lcp", lcp, LCP_MAX_MS, where))

    cls = _num(field.get("cls"))
    where = "field"
    if cls is None:
        cls, where = _num(lab.get("cls")), "lab"
    if cls is not None and cls > CLS_MAX:
        out.append(("cls", cls, CLS_MAX, where))

    # INP only exists in field data: Lighthouse reports TBT, not INP.
    inp = _num(field.get("inp_ms"))
    if inp is not None and inp > INP_MAX_MS:
        out.append(("inp", inp, INP_MAX_MS, "field"))
    return out


CHECK_OF = {"lcp": "cwv_lcp_slow", "cls": "cwv_cls_high", "inp": "cwv_inp_slow"}


def run(ctx):
    pagespeed = getattr(ctx, "pagespeed", None)
    if not pagespeed:
        return [{"check_id": "cwv_not_measured", "severity": "info",
                 "details": {"hint": "لم يتم تشغيل PageSpeed لهذا المشروع بعد"}}]
    out = []
    for metric, value, limit, where in verdicts(pagespeed):
        out.append({"check_id": CHECK_OF[metric], "severity": "medium",
                    "details": {"metric": metric, "value": value, "limit": limit,
                                "measured_by": where, "url": pagespeed.get("url"),
                                "measured_at": pagespeed.get("measured_at")}})
    return out


register(Check("cwv_lcp_slow", "medium", "LCP أبطأ من الحد", "LCP above the threshold",
               "أكبر عنصر في الصفحة بيتأخر أكتر من 2.5 ثانية، وده من مؤشرات تجربة الصفحة اللي جوجل بتقيسها.",
               "The largest element takes longer than 2.5s, one of the page-experience signals Google measures.",
               "اضغط الصورة/الفيديو الأساسي، وقلل الجافاسكريبت في أول الصفحة، وحسّن الاستضافة.",
               "Compress the hero image/video, cut blocking JavaScript, improve hosting.", run))
register(Check("cwv_cls_high", "medium", "CLS أعلى من الحد", "CLS above the threshold",
               "عناصر الصفحة بتتحرك أثناء التحميل بأكتر من 0.1، فالمستخدم بيضغط على حاجة غير اللي شافها.",
               "Elements shift during load by more than 0.1, so people tap the wrong thing.",
               "حدد أبعاد الصور والإعلانات، واحجز مساحة الخطوط قبل تحميلها.",
               "Set image and ad dimensions, reserve space for fonts before they load.", run))
register(Check("cwv_inp_slow", "medium", "INP أبطأ من الحد", "INP above the threshold",
               "استجابة الصفحة للضغط والكتابة أبطأ من 200 مللي ثانية حسب بيانات المستخدمين الحقيقيين.",
               "The page answers taps and typing slower than 200ms in real-user data.",
               "قلل الجافاسكريبت الطويل، وافصل المهام الثقيلة، وأجّل السكربتات اللي مش ضرورية.",
               "Break up long JavaScript tasks and defer non-critical scripts.", run))
register(Check("cwv_not_measured", "info", "Core Web Vitals مش مقاسة", "Core Web Vitals not measured",
               "مفيش نتيجة PageSpeed مخزّنة للمشروع، فالفحص مش بيقدر يحكم على LCP وCLS وINP.",
               "No PageSpeed result is stored for this project, so LCP, CLS and INP cannot be judged.",
               "شغّل قياس PageSpeed من صفحة المشروع، والفحص هيكمل تلقائيًا في المسح اللي بعده.",
               "Run the PageSpeed measurement from the project page; the next scan picks it up.", run))

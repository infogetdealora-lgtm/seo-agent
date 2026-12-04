"""Weekly planner (Phase 2, spec item 4).

score = impact x confidence / effort. Max 10 tasks per week. Every task
carries Arabic + English titles, a one-line reason, qualitative expected
effect only (never promises rankings), and links to its evidence."""
import datetime as dt
from app.db.models import Opportunity, Task

MAX_TASKS = 10

# impact/effort/confidence per opportunity type (documented, static)
PROFILE = {
    "near_page_one":   {"impact": 4, "effort": 2, "confidence": 3},
    "low_ctr":         {"impact": 3, "effort": 1, "confidence": 3},
    "cannibalization": {"impact": 3, "effort": 3, "confidence": 2},
    "dropped":         {"impact": 4, "effort": 2, "confidence": 2},
}

TITLES = {
    "near_page_one": {
        "ar": "حسّن صفحة «{target}» — قريبة من الصفحة الأولى",
        "en": "Improve the page for \"{target}\" — close to page one",
        "reason_ar": "تحقق هذه الكلمة ظهورًا جيدًا لكن ترتيبها بعد الصفحة الأولى؛ قد يقدّمها تحسين المحتوى والعنوان.",
        "reason_en": "This query gets real impressions just beyond page one; better content and titles can move it up.",
        "effect_ar": "ظهور وزيارات أعلى لهذه الكلمة مع الوقت",
        "effect_en": "Gradual visibility and traffic gains for this query",
    },
    "low_ctr": {
        "ar": "أعد كتابة عنوان ووصف صفحة تظهر كثيرًا ولا يُنقر عليها",
        "en": "Rewrite the title and description of a high-impression, low-click page",
        "reason_ar": "تظهر الصفحة في النتائج كثيرًا لكن نسبة النقر أقل من المتوقع لترتيبها؛ سيجذب عنوان أوضح نقرات أكثر.",
        "reason_en": "The page shows up often but its click rate is below what its position should bring; a clearer title will win more clicks.",
        "effect_ar": "نقرات أكثر من الظهور الحالي نفسه",
        "effect_en": "More clicks from the visibility you already have",
    },
    "cannibalization": {
        "ar": "وحّد الصفحات المتنافسة على كلمة «{target}»",
        "en": "Consolidate pages competing for \"{target}\"",
        "reason_ar": "تتنافس أكثر من صفحة على الكلمة نفسها فتُضعف إحداها الأخرى؛ يقوّي دمجها أو توضيح الصفحة الأساسية الإشارة.",
        "reason_en": "Several pages compete for one query and dilute each other; merging or clarifying the main page strengthens the signal.",
        "effect_ar": "ترتيب أوضح وأثبت لهذه الكلمة",
        "effect_en": "A clearer, steadier ranking for this query",
    },
    "dropped": {
        "ar": "راجع كلمة «{target}» — انخفض ظهورها بشكل حاد",
        "en": "Review \"{target}\" — its visibility dropped sharply",
        "reason_ar": "كانت هذه الكلمة تحقق ظهورًا ونقرات ثم انخفضت بقوة مؤخرًا؛ تلزم مراجعة الصفحة والتحديثات الأخيرة.",
        "reason_en": "This query used to bring impressions and clicks and fell sharply lately; the page and recent changes need a review.",
        "effect_ar": "استرجاع الظهور المفقود تدريجيًا",
        "effect_en": "Gradual recovery of the lost visibility",
    },
}


def iso_week(today=None) -> str:
    today = today or dt.date.today()
    y, w, _ = today.isocalendar()
    return f"{y}-W{w:02d}"


def generate_weekly_tasks(db, project_id, today=None) -> list[Task]:
    """Build this week's task list from open opportunities. Idempotent per
    week: regenerating replaces the project's open tasks of the same week."""
    today = today or dt.date.today()
    week = iso_week(today)
    opps = (db.query(Opportunity)
            .filter_by(project_id=project_id, status="open")
            .order_by(Opportunity.score.desc()).all())

    scored = []
    for o in opps:
        prof = PROFILE.get(o.type)
        if not prof:
            continue
        score = prof["impact"] * prof["confidence"] / prof["effort"] * (1 + o.score / 100)
        scored.append((score, prof, o))
    scored.sort(key=lambda x: -x[0])

    (db.query(Task).filter_by(project_id=project_id, week=week, status="open")
     .delete(synchronize_session=False))
    db.flush()

    tasks = []
    for score, prof, o in scored[:MAX_TASKS]:
        texts = TITLES[o.type]
        t = Task(project_id=project_id, week=week,
                 title_ar=texts["ar"].format(target=o.target[:80]),
                 title_en=texts["en"].format(target=o.target[:80]),
                 impact=prof["impact"], effort=prof["effort"], status="open",
                 linked_changes={"opportunity_id": o.id, "type": o.type,
                                 "evidence": o.evidence,
                                 "reason_ar": texts["reason_ar"],
                                 "reason_en": texts["reason_en"],
                                 "effect_ar": texts["effect_ar"],
                                 "effect_en": texts["effect_en"]})
        db.add(t)
        tasks.append(t)
    db.commit()
    return tasks

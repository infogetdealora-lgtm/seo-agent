"""Alerts and the weekly digest for the code audit.

Alert wording rule (parent decision, 2026-12-03): the audit reports what it
can see - page, text, terms, link, evidence date - and says "needs a fresh
cart test" for stale codes. It never says a code is active.
"""
import datetime as dt

from app.db.models import Alert, CodeCheck, CouponCode, CodePage
from . import evidence

ALERT_DEDUPE_DAYS = 7

ALERT_TYPES = {
    "missing": "code_missing",
    "not_text": "code_not_text",
    "broken": "code_link_broken",
    "stale": "code_stale",
    "terms_generic": "code_terms_generic",
}
ESCALATE_TYPE = "code_escalate"


def _recent_alert(session, project_id: int, atype: str, code_id: int, now) -> bool:
    cutoff = now - dt.timedelta(days=ALERT_DEDUPE_DAYS)
    q = (session.query(Alert.id)
         .filter(Alert.project_id == project_id, Alert.type == atype,
                 Alert.created_at >= cutoff))
    for (payload,) in q.with_entities(Alert.payload).all():
        if isinstance(payload, dict) and payload.get("code_id") == code_id:
            return True
    return False


def create_alerts(session, project_id: int, checks, now=None) -> int:
    """One alert per (type, code) per 7 days. `checks` are the CodeCheck rows
    of this run, already linked to their CouponCode."""
    now = now or dt.datetime.utcnow()
    created = 0
    for chk, code in checks:
        wanted = []
        if chk.verdict in ALERT_TYPES:
            wanted.append(ALERT_TYPES[chk.verdict])
        if chk.evidence_age_days is not None and chk.evidence_age_days > evidence.ESCALATE_DAYS:
            wanted.append(ESCALATE_TYPE)
        elif chk.evidence_age_days is not None and chk.evidence_age_days > evidence.STALE_DAYS:
            wanted.append(ALERT_TYPES["stale"])
        if chk.terms_state == "generic":
            wanted.append(ALERT_TYPES["terms_generic"])
        for atype in dict.fromkeys(wanted):
            if _recent_alert(session, project_id, atype, code.id, now):
                continue
            session.add(Alert(project_id=project_id, type=atype, payload={
                "code_id": code.id,
                "code": code.code,
                "store": code.store_name,
                "lang": chk.lang,
                "verdict": chk.verdict,
                "link_host": chk.link_host,
                "link_verdict": chk.link_verdict,
                "evidence_tier": chk.evidence_tier,
                "evidence_date": chk.evidence_date.isoformat() if chk.evidence_date else None,
                "age_days": chk.evidence_age_days,
                "terms_state": chk.terms_state,
            }))
            created += 1
    return created


def build_digest(session, project, run) -> dict:
    """Counters + the per-code rows the report and the /codes page render."""
    rows = (session.query(CodeCheck, CouponCode, CodePage)
            .join(CouponCode, CodeCheck.code_id == CouponCode.id)
            .outerjoin(CodePage, CodeCheck.page_id == CodePage.id)
            .filter(CodeCheck.run_id == run.id)
            .all())
    total = len(rows)
    page_ok = sum(1 for c, _k, _p in rows if c.page_ok)
    is_text = sum(1 for c, _k, _p in rows if c.code_is_text)
    link_ok = sum(1 for c, _k, _p in rows if c.link_ok)
    fresh = sum(1 for c, _k, _p in rows
                if c.evidence_age_days is not None
                and c.evidence_age_days <= evidence.STALE_DAYS)
    tested = sum(1 for c, _k, _p in rows if c.evidence_tier == "tested")
    stale = [c for c, _k, _p in rows
             if c.evidence_age_days is not None
             and c.evidence_age_days > evidence.STALE_DAYS]
    escalate = [c for c, _k, _p in rows
                if c.evidence_age_days is not None
                and c.evidence_age_days > evidence.ESCALATE_DAYS]
    unverified = [c for c, _k, _p in rows if c.evidence_tier == "unverified"]
    problems = [c for c, _k, _p in rows if c.verdict != "ok"]
    oldest = max((c for c, _k, _p in rows if c.evidence_age_days is not None),
                 key=lambda c: c.evidence_age_days, default=None)
    stores = {k.store_name for _c, k, _p in rows if k.store_name}
    return {
        "run_id": run.id,
        "project": project.name,
        "status": run.status,
        "started_at": run.started_at,
        "finished_at": run.finished_at,
        "pages_checked": run.pages_checked,
        "codes_checked": run.codes_checked,
        "alerts_created": run.alerts_created,
        "total_checks": total,
        "page_ok": page_ok, "is_text": is_text, "link_ok": link_ok,
        "fresh": fresh, "tested": tested,
        "stale": len(stale), "escalate": len(escalate),
        "unverified": len(unverified), "problems": len(problems),
        "stores": len(stores),
        "oldest_age_days": oldest.evidence_age_days if oldest else None,
        "oldest_code": oldest and None,
        "rows": rows,
    }


def summary_ar(digest: dict) -> str:
    """One-paragraph Arabic summary for the weekly report."""
    d = digest
    if not d["total_checks"]:
        return "مفيش أكواد اتفحصت في التشغيل ده."
    lines = [
        f"فحص الأكواد: {d['total_checks']} فحص على {d['stores']} متجر.",
        f"الصفحة موجودة: {d['page_ok']}/{d['total_checks']} · "
        f"الكود نص: {d['is_text']}/{d['total_checks']} · "
        f"الرابط يوصل: {d['link_ok']}/{d['total_checks']}.",
        f"دليل تحت 30 يوم: {d['fresh']}/{d['total_checks']} "
        f"(منها {d['tested']} بتجربة سلة مسجلة).",
        f"أكواد قديمة (أكبر من 30 يوم): {d['stale']} · "
        f"محتاجة تجربة سلة (أكبر من {evidence.ESCALATE_DAYS} يوم): {d['escalate']} · "
        f"بلا أي تاريخ دليل: {d['unverified']}.",
        f"مشاكل مفتوحة (صفحة/نص/رابط): {d['problems']}.",
        "الفحص بيتحقق من وجود الكود ووصف شروطه والرابط. مش بيتحقق إنه شغال "
        "عند الدفع. كلمة فعال/مجرب بتيجي بس من تجربة سلة مسجلة بصورة وإجمالي، "
        "أو من المتجر.",
    ]
    return "\n".join(lines)


def summary_ar_plain() -> str:
    """The Ahmed-facing version: no numbers, names and titles only
    (governing rule 3, checklist 2026-12-03)."""
    return (
        "فحص الأكواد الأسبوعي شغال. بيتحقق إن صفحة المتجر موجودة، والكود مكتوب "
        "نص في الصفحة، والشروط موصوفة، والرابط بيوصل للمتجر. وبينبّه على "
        "الأكواد القديمة اللي محتاجة تجربة سلة. ومش بيدّعي إن أي كود شغال."
    )

"""Email notifications: the scan report as a message the owner can forward.

The app already mails sign-in codes. This adds the one message an owner
actually wants in his inbox — what the last scan found, in numbers, with the
link — composed in Arabic and English in the same message so nothing has to be
translated by hand (Ahmed, 2026-12-08).

Composing is pure: `report_email` never sends, so the preview page shows
exactly the bytes that will go out. Sending is one call to the mailer.
"""
from __future__ import annotations

from app.web import mailer

SEVERITY_ORDER = (("critical", "حرجة", "Critical"),
                  ("high", "عالية", "High"),
                  ("medium", "متوسطة", "Medium"),
                  ("low", "منخفضة", "Low"))


def _count(counts: dict, key: str) -> int:
    try:
        return int((counts or {}).get(key, 0) or 0)
    except (TypeError, ValueError):
        return 0


def report_email(project, counts: dict, scan_label: str = "",
                 base_url: str = "", lang: str = "ar") -> dict:
    """The exact subject and body of the report email, both languages."""
    name = getattr(project, "name", "") or ""
    site = getattr(project, "base_url", "") or ""
    total = sum(_count(counts, key) for key, _ar, _en in SEVERITY_ORDER)
    link = f"{base_url.rstrip('/')}/projects/{getattr(project, 'id', '')}/report"

    ar_lines = [f"ظهور — تقرير فحص {name}", f"الموقع: {site}"]
    if scan_label:
        ar_lines.append(f"آخر فحص: {scan_label}")
    ar_lines.append(" · ".join(f"{ar}: {_count(counts, key)}"
                               for key, ar, _en in SEVERITY_ORDER))
    ar_lines.append(f"إجمالي المشاكل: {total}")
    ar_lines.append(f"التقرير: {link}")

    en_lines = [f"Zuhoor — scan report for {name}", f"Site: {site}"]
    if scan_label:
        en_lines.append(f"Last scan: {scan_label}")
    en_lines.append(" · ".join(f"{en}: {_count(counts, key)}"
                               for key, _ar, en in SEVERITY_ORDER))
    en_lines.append(f"Total issues: {total}")
    en_lines.append(f"Report: {link}")

    subject = f"ظهور — تقرير فحص {name} · Zuhoor scan report"
    body = "\n".join(ar_lines) + "\n\n" + "\n".join(en_lines) + "\n"
    return {"subject": subject, "body": body, "total": total}


def send_report(to: str, project, counts: dict, scan_label: str = "",
                base_url: str = "") -> dict:
    """Send the composed report. Returns the message plus whether it went out."""
    msg = report_email(project, counts, scan_label=scan_label, base_url=base_url)
    sent = False
    try:
        sent = bool(mailer.send_email(to, msg["subject"], msg["body"]))
    except Exception:  # noqa: BLE001 - a failed mail never breaks the page
        sent = False
    return {**msg, "to": to, "sent": sent}

FLAG = "notify_scan_email"


def notify_scan_done(session, run, base_url: str = "") -> bool:
    """Mail the finished scan to the owner, only if he switched it on.

    The switch lives in user_flags (a table create_all already makes, so no
    ALTER and no migration risk). Everything is wrapped: a dead mail server
    must never turn a finished scan into a failed one (Ahmed, 2026-12-09)."""
    try:
        from sqlalchemy import func
        from app.db.models import Issue, Project, User, UserFlag
        proj = session.query(Project).filter_by(id=run.project_id).first()
        if proj is None or not getattr(proj, "user_id", None):
            return False
        on = (session.query(UserFlag.id)
              .filter_by(user_id=proj.user_id, key=FLAG).first())
        if on is None:
            return False
        owner = session.query(User).filter_by(id=proj.user_id).first()
        if owner is None or not owner.email:
            return False
        rows = (session.query(Issue.severity, func.count(Issue.id))
                .filter(Issue.crawl_run_id == run.id)
                .group_by(Issue.severity).all())
        counts = {sev: int(n) for sev, n in rows}
        label = run.started_at.strftime("%Y-%m-%d %H:%M") if run.started_at else ""
        msg = send_report(owner.email, proj, counts, scan_label=label,
                          base_url=base_url)
        return bool(msg.get("sent"))
    except Exception:  # noqa: BLE001 - a failed mail never breaks a scan
        return False

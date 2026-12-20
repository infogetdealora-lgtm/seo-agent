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


# ---- Telegram (item 61, 2026-12-18) ----
# The owner asked for scan notifications by email and/or Telegram. The email
# half is a per-account switch; Telegram has no switch of its own because the
# bot token and the chat id can only be put in the server environment by the
# owner himself, so their presence is the consent. With no token the feature is
# dormant: nothing is sent and nothing fails.
TG_TOKEN_ENV = "TELEGRAM_BOT_TOKEN"
TG_CHAT_ENV = "TELEGRAM_CHAT_ID"


def telegram_configured() -> bool:
    import os as _os
    return bool((_os.environ.get(TG_TOKEN_ENV) or "").strip()
                and (_os.environ.get(TG_CHAT_ENV) or "").strip())


def telegram_send(text: str) -> bool:
    """One message to the owner's chat. Returns whether Telegram took it.

    Never raises: a chat that is down must not turn a finished scan into a
    failed one, the same rule the mail path follows."""
    import json as _json
    import os as _os
    import urllib.request as _rq
    if not telegram_configured() or not (text or "").strip():
        return False
    token = (_os.environ.get(TG_TOKEN_ENV) or "").strip()
    chat = (_os.environ.get(TG_CHAT_ENV) or "").strip()
    body = _json.dumps({"chat_id": chat, "text": text[:4000],
                        "disable_web_page_preview": True}).encode()
    req = _rq.Request(f"https://api.telegram.org/bot{token}/sendMessage",
                      data=body, headers={"Content-Type": "application/json"})
    try:
        with _rq.urlopen(req, timeout=10) as resp:
            return 200 <= resp.status < 300
    except Exception:  # noqa: BLE001 - a dead bot is not a broken scan
        return False


def telegram_scan_text(project, counts: dict, scan_label: str = "",
                       base_url: str = "") -> str:
    """The scan result as one short chat message, in the owner's language."""
    msg = report_email(project, counts, scan_label=scan_label, base_url=base_url)
    lines = [msg["subject"], ""]
    lines.append(msg["body"].strip()[:1500])
    return "\n".join(lines)


# Where a finished scan is reported when Telegram is not configured. The
# mailbox is the one the owner reads; the mailer that already sends the sign-in
# codes carries it, so no new provider and no new key (Ahmed, 2026-12-20).
NOTIFY_EMAIL = "info.getdealora@gmail.com"


def notify_scan_done(session, run, base_url: str = "") -> bool:
    """Tell the owner a scan finished. One send point, two channels.

    Telegram when the bot is configured in the environment; otherwise the same
    report goes by email to NOTIFY_EMAIL through the mailer. Either way it does
    not wait for the per-account switch: a finished scan never ends silently.
    The switch still governs the extra copy to the account owner.

    Everything is wrapped: a dead mail server must never turn a finished scan
    into a failed one (Ahmed, 2026-12-09)."""
    try:
        from sqlalchemy import func
        from app.db.models import Issue, Project, User, UserFlag
        proj = session.query(Project).filter_by(id=run.project_id).first()
        if proj is None:
            return False
        rows = (session.query(Issue.severity, func.count(Issue.id))
                .filter(Issue.crawl_run_id == run.id)
                .group_by(Issue.severity).all())
        counts = {sev: int(n) for sev, n in rows}
        label = run.started_at.strftime("%Y-%m-%d %H:%M") if run.started_at else ""
        told = False
        delivered = set()
        # Telegram first: the token in the environment is the owner's own
        # instruction (item 61). Without it the same report goes by email, so
        # the channel is a fact of the environment, not of the code.
        if telegram_configured():
            told = telegram_send(telegram_scan_text(proj, counts, scan_label=label,
                                                  base_url=base_url))
        else:
            fallback = send_report(NOTIFY_EMAIL, proj, counts, scan_label=label,
                                   base_url=base_url)
            delivered.add(NOTIFY_EMAIL)
            told = bool(fallback.get("sent"))
        if not getattr(proj, "user_id", None):
            return told
        on = (session.query(UserFlag.id)
              .filter_by(user_id=proj.user_id, key=FLAG).first())
        if on is None:
            return told
        owner = session.query(User).filter_by(id=proj.user_id).first()
        if owner is None or not owner.email or owner.email in delivered:
            return told
        msg = send_report(owner.email, proj, counts, scan_label=label,
                          base_url=base_url)
        return bool(msg.get("sent") or told)
    except Exception:  # noqa: BLE001 - a failed mail never breaks a scan
        return False

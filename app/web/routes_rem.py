"""Competitor teardown, slice 1: collect REM evidence for a competitor domain.

No AI in this slice. The page shows the deterministic channel scorecard, the
evidence index and the unknowns with their manual-check links. Writing the
report with the customer's own provider key is slice 2.

Rate limits live in app.core.authlimit: one run per project every 60 s and 20
runs per user per day. They are checked twice, on purpose: in this process
(a burst never reaches the database) and on the rows themselves (a restart or
a second instance cannot be used to skip the window). A teardown is ~20 reads
of someone else's public site and the free host runs one worker, so this is
politeness, not throttling.
"""
from __future__ import annotations

import html
import threading
from datetime import timedelta
from urllib.parse import quote_plus

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from sqlalchemy.orm import Session

from app.core import authlimit
from app.core.rem.collect import RemError, collect, counts, normalize_domain
from app.db.models import Project, RemRun, utcnow
from app.db.session import get_db
from app.web import csrf
from .routes import lang_of, owned_project, require_user

router = APIRouter()

COOLDOWN_S = authlimit.REM_GAP_S
DAILY_CAP = authlimit.REM_DAY_LIMIT

CHANNEL_LABELS = {
    "paid_meta": ("إعلانات ميتا", "Meta ads"),
    "paid_google": ("إعلانات جوجل", "Google ads"),
    "paid_linkedin": ("إعلانات لينكد إن", "LinkedIn ads"),
    "paid_reddit": ("إعلانات ريديت", "Reddit ads"),
    "paid_tiktok": ("إعلانات تيك توك", "TikTok ads"),
    "paid_apple": ("إعلانات آب ستور", "Apple Search Ads"),
    "organic_tiktok": ("تيك توك", "TikTok"),
    "organic_instagram": ("إنستجرام", "Instagram"),
    "organic_youtube": ("يوتيوب", "YouTube"),
    "organic_x": ("إكس", "X"),
    "organic_linkedin": ("لينكد إن", "LinkedIn"),
    "seo": ("SEO", "SEO"),
    "geo": ("محركات AI", "AI search"),
    "founder_led": ("حساب المؤسس", "Founder-led"),
    "reddit_marketing": ("ريديت", "Reddit"),
    "community": ("مجتمعات", "Community"),
    "launches": ("إطلاق (HN/PH)", "Launches (HN/PH)"),
    "app_store": ("متاجر التطبيقات", "App stores"),
    "lifecycle": ("إيميل/دورة حياة", "Email/lifecycle"),
    "affiliate": ("برنامج أفلييت", "Affiliate program"),
    "sales_led": ("بيع مباشر", "Sales-led"),
}

KEEP_RUNS = 20  # runs kept per project; older ones (and their bundles) are deleted

STATUS_LABELS = {
    "dormant": ("خامل", "dormant"),
    "active": ("شغّال", "active"),
    "likely": ("محتمل", "likely"),
    "none": ("مفيش دليل", "no evidence"),
    "unknown": ("مش متحقق", "unknown"),
}

STATUS_CLASS = {"active": "ok", "likely": "mid", "none": "dim", "unknown": "unk", "dormant": "dim"}

COPY = {
    "ar": {
        "title": "تفكيك المنافس",
        "lead": "حط دومين منافس. بنجمع اللي هو ظاهر للعامة ونعرضه بالأدلة، وبنقول صريح إيه اللي مش عارفينه.",
        "domain": "دومين المنافس",
        "run": "ابدأ التفكيك",
        "running": "بيتجمع… الصفحة هتتحدث لوحدها",
        "failed": "التفكيك فشل",
        "none_yet": "لسه مفيش تفكيك. ابدأ بواحد فوق.",
        "channels": "القنوات",
        "evidence": "فهرس الأدلة",
        "unknowns": "اللي مش عارفينه",
        "manual": "افحص بنفسك",
        "runs": "تشغيلات سابقة",
        "delete": "احذف التشغيل",
        "channel": "القناة",
        "status": "الحالة",
        "signal": "اللي شفناه",
        "source": "المصدر",
        "item": "الدليل",
        "reason": "ليه مش عارفينه",
        "notice_bad_domain": "الدومين مش صالح. اكتب دومين زي example.com بدون https أو مسار.",
        "notice_too_soon": "في تفكيك لسه شغال أو خلص من أقل من دقيقة. استنى شوية.",
        "notice_daily_cap": "وصلت لحد التفكيكات في اليوم. جرب بكره.",
        "n_evidence": "دليل",
        "n_unknown": "مجهول",
        "n_channel": "قناة",
        "unknown_note": "«مش متحقق» مش معناها «مش بيعمل» — معناها إننا مقدرناش نتأكد من برة.",
    },
    "en": {
        "title": "Competitor teardown",
        "lead": "Paste a competitor domain. We collect what is publicly visible and show it with evidence, and we say plainly what we could not check.",
        "domain": "Competitor domain",
        "run": "Start teardown",
        "running": "Collecting… this page refreshes itself",
        "failed": "The teardown failed",
        "none_yet": "No teardown yet. Start one above.",
        "channels": "Channels",
        "evidence": "Evidence index",
        "unknowns": "What we could not check",
        "manual": "Check it yourself",
        "runs": "Earlier runs",
        "delete": "Delete this run",
        "channel": "Channel",
        "status": "Status",
        "signal": "What we saw",
        "source": "Source",
        "item": "Evidence",
        "reason": "Why we could not check",
        "notice_bad_domain": "That is not a valid domain. Use example.com with no https and no path.",
        "notice_too_soon": "A teardown is running or finished under a minute ago. Give it a moment.",
        "notice_daily_cap": "You reached today's teardown limit. Try tomorrow.",
        "n_evidence": "evidence",
        "n_unknown": "unknown",
        "n_channel": "channels",
        "unknown_note": "\"unknown\" does not mean \"they don't do it\" — it means we could not confirm it from outside.",
    },
}

NOTICES = ("bad_domain", "too_soon", "daily_cap")

# The page carries its own style, the same way /projects/{id}/aeo does. Colours
# are the approved ones: dark navy ground, gold accent. No violet anywhere.
STYLE = """
body{font-family:system-ui,-apple-system,"Segoe UI",Tahoma,sans-serif;margin:0;
  background:#0f1020;color:#f2f1fa;padding:24px;line-height:1.7}
.wrap{max-width:1000px;margin:0 auto}
h1{font-size:24px;margin:0 0 6px} h2{font-size:18px;margin:28px 0 6px}
p{margin:6px 0} .muted{color:#b9b8cf;font-size:14px}
a{color:#f5c451}
table{width:100%;border-collapse:collapse;margin:10px 0;table-layout:fixed}
th,td{padding:7px 9px;border-bottom:1px solid #2a2b45;text-align:start;
  font-size:14px;vertical-align:top;overflow-wrap:anywhere}
th{color:#b9b8cf;font-weight:600;font-size:13px}
form{display:flex;gap:8px;margin:14px 0;flex-wrap:wrap}
input[type=text]{flex:1;min-width:220px;padding:9px 11px;border-radius:8px;
  border:1px solid #2a2b45;background:#181933;color:#f2f1fa;font-size:15px}
button{padding:9px 16px;border:0;border-radius:8px;background:#f5c451;color:#1a1508;
  font-weight:700;font-size:15px;cursor:pointer}
.pill{display:inline-block;padding:1px 9px;border-radius:999px;font-size:12px;
  background:#22233c}
.ok{color:#7ee0a8} .mid{color:#f5c451} .dim{color:#b9b8cf} .unk{color:#8ec5ff}
.ok,.mid,.dim,.unk{white-space:nowrap}
.bad{color:#ff9a9a}
button.ghost{background:#22233c;color:#f2f1fa;font-weight:600;font-size:13px;padding:5px 12px}
ul{padding-inline-start:18px} li{margin:6px 0}
"""


# ---------------------------------------------------------------- helpers

def _too_soon(db: Session, project_id: int) -> bool:
    last = (db.query(RemRun).filter_by(project_id=project_id)
              .order_by(RemRun.id.desc()).first())
    return bool(last and last.created_at and
                last.created_at > utcnow() - timedelta(seconds=COOLDOWN_S))


def _over_cap(db: Session, user_id: int | None) -> bool:
    if not user_id:
        return False
    since = utcnow() - timedelta(days=1)
    n = (db.query(RemRun)
           .filter(RemRun.user_id == user_id, RemRun.created_at >= since)
           .count())
    return n >= DAILY_CAP


def _prune(db: Session, project_id: int) -> int:
    """Keep the newest KEEP_RUNS runs of a project; delete the rest."""
    keep = [r.id for r in db.query(RemRun.id).filter_by(project_id=project_id)
            .order_by(RemRun.id.desc()).limit(KEEP_RUNS).all()]
    if len(keep) < KEEP_RUNS:
        return 0
    n = (db.query(RemRun).filter(RemRun.project_id == project_id,
                                 RemRun.id.notin_(keep))
           .delete(synchronize_session=False))
    db.commit()
    return n


def _collect_into(run_id: int, session_factory=None) -> None:
    """Background worker: one subprocess, then one commit. Never raises."""
    if session_factory is None:
        from app.db.session import SessionLocal as session_factory

    db = session_factory()
    try:
        row = db.get(RemRun, run_id)
        if not row:
            return
        try:
            bundle = collect(row.domain)
        except RemError as exc:
            row.status = "failed"
            row.error = f"{exc.code}: {exc.detail}"[:400]
        else:
            n = counts(bundle)
            row.bundle = bundle
            row.scorecard = bundle.get("scorecard") or []
            row.evidence_count = n["evidence"]
            row.unknown_count = n["unknowns"]
            row.harness = str((bundle.get("harness") or {}).get("version") or "")[:40]
            row.status = "done"
            row.error = None
        row.finished_at = utcnow()
        db.commit()
    finally:
        db.close()


# ---------------------------------------------------------------- routes

@router.get("/projects/{pid}/competitors", response_class=HTMLResponse)
def competitors_page(request: Request, pid: int, run: int = 0,
                     notice: str = "", db: Session = Depends(get_db)):
    redir = require_user(request)
    if redir:
        return redir
    project = owned_project(db, pid, request)
    if not project:
        return RedirectResponse("/?notice=not_found", status_code=303)
    lang = lang_of(request) if lang_of(request) in COPY else "ar"
    runs = (db.query(RemRun).filter_by(project_id=pid)
              .order_by(RemRun.id.desc()).limit(20).all())
    current = next((r for r in runs if r.id == run), runs[0] if runs else None)
    return HTMLResponse(_html(project, runs, current, COPY[lang], lang,
                              notice if notice in NOTICES else "",
                              csrf.token_for(request)))


@router.post("/projects/{pid}/competitors")
def competitors_start(request: Request, pid: int, domain: str = Form(""),
                      db: Session = Depends(get_db)):
    redir = require_user(request)
    if redir:
        return redir
    project = owned_project(db, pid, request)
    if not project:
        return RedirectResponse("/?notice=not_found", status_code=303)
    base = f"/projects/{pid}/competitors"
    try:
        clean = normalize_domain(domain)
    except RemError:
        return RedirectResponse(f"{base}?notice=bad_domain", status_code=303)
    if _too_soon(db, pid):
        return RedirectResponse(f"{base}?notice=too_soon", status_code=303)
    if _over_cap(db, project.user_id):
        return RedirectResponse(f"{base}?notice=daily_cap", status_code=303)
    allowed, reason = authlimit.rem_allowed(f"rem:{project.user_id or 'anon'}")
    if not allowed:
        return RedirectResponse(f"{base}?notice={reason}", status_code=303)

    row = RemRun(project_id=pid, user_id=project.user_id, domain=clean,
                 status="running")
    db.add(row)
    db.commit()
    db.refresh(row)
    _prune(db, pid)
    authlimit.rem_record(f"rem:{project.user_id or 'anon'}")
    threading.Thread(target=_collect_into, args=(row.id,), daemon=True).start()
    return RedirectResponse(f"{base}?run={row.id}", status_code=303)


@router.post("/projects/{pid}/competitors/{run_id}/delete")
def competitors_delete(request: Request, pid: int, run_id: int,
                       db: Session = Depends(get_db)):
    redir = require_user(request)
    if redir:
        return redir
    if not owned_project(db, pid, request):
        return RedirectResponse("/?notice=not_found", status_code=303)
    row = db.get(RemRun, run_id)
    if row and row.project_id == pid:
        db.delete(row)  # a worker still running for it finds no row and stops
        db.commit()
    return RedirectResponse(f"/projects/{pid}/competitors", status_code=303)


@router.get("/projects/{pid}/competitors/{run_id}.json")
def competitors_status(request: Request, pid: int, run_id: int,
                       db: Session = Depends(get_db)):
    redir = require_user(request)
    if redir:
        return redir
    if not owned_project(db, pid, request):
        return JSONResponse({"error": "not_found"}, status_code=404)
    row = db.get(RemRun, run_id)
    if not row or row.project_id != pid:
        return JSONResponse({"error": "not_found"}, status_code=404)
    return JSONResponse({
        "id": row.id, "domain": row.domain, "status": row.status,
        "evidence": row.evidence_count or 0, "unknowns": row.unknown_count or 0,
        "error": row.error or "",
    })


# ---------------------------------------------------------------- html

def _esc(value) -> str:
    return html.escape(str(value if value is not None else ""))


def _label(key: str, i: int) -> str:
    return CHANNEL_LABELS.get(key, (key, key))[i]


def _html(project: Project, runs: list, row: RemRun | None, c: dict, lang: str,
          notice: str, token: str = "") -> str:
    i = 0 if lang == "ar" else 1
    dir_attr = "rtl" if lang == "ar" else "ltr"
    parts = [
        "<!doctype html><html lang='%s' dir='%s'><head><meta charset='utf-8'>"
        "<meta name='viewport' content='width=device-width,initial-scale=1'>"
        "<title>%s — %s</title>" % (lang, dir_attr, _esc(c["title"]), _esc(project.name))
    ]
    if row is not None and row.status == "running":
        parts.append("<meta http-equiv='refresh' content='3'>")
    parts.append("<style>%s</style></head><body><div class='wrap'>" % STYLE)
    parts.append("<h1>%s</h1><p class='muted'>%s</p>"
                 % (_esc(c["title"]), _esc(c["lead"])))
    if notice:
        parts.append("<p class='bad'>%s</p>" % _esc(c["notice_" + notice]))
    parts.append(
        "<form method='post' action='/projects/%d/competitors'>"
        "<input type='hidden' name='csrf_token' value='%s'>"
        "<input type='text' name='domain' placeholder='coupnk.com' required>"
        "<button type='submit'>%s</button></form>"
        % (project.id, _esc(token), _esc(c["run"]))
    )

    if row is None:
        parts.append("<p class='muted'>%s</p>" % _esc(c["none_yet"]))
    else:
        parts.append("<p><b>%s</b> — " % _esc(row.domain))
        if row.status == "running":
            parts.append("<span class='muted'>%s</span>" % _esc(c["running"]))
        elif row.status == "failed":
            parts.append("<span class='bad'>%s: %s</span>"
                         % (_esc(c["failed"]), _esc(row.error or "")))
        else:
            parts.append("<span class='ok'><b>%d</b> %s · <b>%d</b> %s · <b>%d</b> %s</span>"
                         % (row.evidence_count or 0, _esc(c["n_evidence"]),
                            row.unknown_count or 0, _esc(c["n_unknown"]),
                            len(row.scorecard or []), _esc(c["n_channel"])))
        parts.append("</p>")
        parts.append(
            "<form method='post' action='/projects/%d/competitors/%d/delete'>"
            "<input type='hidden' name='csrf_token' value='%s'>"
            "<button type='submit' class='ghost'>%s</button></form>"
            % (project.id, row.id, _esc(token), _esc(c["delete"])))

        if row.scorecard:
            parts.append("<h2>%s</h2><table><tr><th>%s</th><th>%s</th><th>%s</th></tr>"
                         % (_esc(c["channels"]), _esc(c["channel"]),
                            _esc(c["status"]), _esc(c["signal"])))
            for ch in row.scorecard:
                key = ch.get("channel", "")
                st = ch.get("status", "")
                parts.append("<tr><td>%s</td><td class='%s'>%s</td><td>%s</td></tr>"
                             % (_esc(_label(key, i)),
                                STATUS_CLASS.get(st, "dim"),
                                _esc(STATUS_LABELS.get(st, (st, st))[i]),
                                _esc(ch.get("signal", ""))))
            parts.append("</table>")

        ev = (row.bundle or {}).get("evidence") or []
        if ev:
            parts.append("<h2>%s</h2><table><tr><th>#</th><th>%s</th><th>%s</th></tr>"
                         % (_esc(c["evidence"]), _esc(c["source"]), _esc(c["item"])))
            for item in ev:
                parts.append(
                    "<tr><td>%s</td><td>%s</td>"
                    "<td><a href='%s' target='_blank' rel='noopener'>%s</a></td></tr>"
                    % (_esc(item.get("id", "")),
                       _esc(_label(item.get("source", ""), i)),
                       _esc(item.get("url", "")), _esc(item.get("title", "")))
                )
            parts.append("</table>")

        unk = (row.bundle or {}).get("unknowns") or []
        if unk:
            parts.append("<h2>%s</h2><p class='muted'>%s</p>"
                         "<table><tr><th>%s</th><th>%s</th><th>%s</th></tr>"
                         % (_esc(c["unknowns"]), _esc(c["unknown_note"]),
                            _esc(c["channel"]), _esc(c["reason"]), _esc(c["manual"])))
            for u in unk:
                # REM supplies a hand-check link for 9 of the 14 unknowns it
                # reported on coupnk.com (measured). Every row still gets one:
                # a plain search for the domain and the channel, which is a
                # starting point, never a claim about what the competitor does.
                link = u.get("manualCheck") or (
                    "https://www.google.com/search?q="
                    + quote_plus("%s %s" % (row.domain, _label(u.get("channel", ""), i)))
                )
                parts.append("<tr><td>%s</td><td>%s</td>"
                             "<td><a href='%s' target='_blank' rel='noopener'>%s</a></td></tr>"
                             % (_esc(_label(u.get("channel", ""), i)),
                                _esc(u.get("reason", "")), _esc(link),
                                _esc(c["manual"])))
            parts.append("</table>")

    if len(runs) > 1:
        parts.append("<h2>%s</h2><ul>" % _esc(c["runs"]))
        for r in runs:
            parts.append("<li><a href='/projects/%d/competitors?run=%d'>%s</a> — %s</li>"
                         % (project.id, r.id, _esc(r.domain), _esc(r.status)))
        parts.append("</ul>")

    parts.append("</div></body></html>")
    return "".join(parts)

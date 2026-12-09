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

import re
import html
import logging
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
from .routes import asset_v, lang_of, owned_project, require_user

router = APIRouter()

log = logging.getLogger("seo_agent.rem")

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

STATUS_LABELS = {
    "active": ("شغّال", "active"),
    "likely": ("محتمل", "likely"),
    "none": ("مفيش دليل", "no evidence"),
    "unknown": ("مش متحقق", "unknown"),
}

STATUS_CLASS = {"active": "ok", "likely": "mid", "none": "dim", "unknown": "unk"}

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
        "sig_no_channel": "مش قادرين نقرا القناة دي دلوقتي",
        "sig_reddit_closed": "ريديت قفلت مكتبة إعلاناتها، فمفيش طريقة رسمية نتأكد من إعلاناتهم",
        "sig_tiktok": "تيك توك مفيش عندها مكتبة إعلانات عامة، فبنراجعها يدوي",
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
        "sig_no_channel": "We could not read this channel right now",
        "sig_reddit_closed": "Reddit closed its ad library, so there is no official way to confirm their ads",
        "sig_tiktok": "TikTok has no public ad library, so we check it by hand",
        "unknown_note": "\"unknown\" does not mean \"they don't do it\" — it means we could not confirm it from outside.",
    },
}

NOTICES = ("bad_domain", "too_soon", "daily_cap")

# REM writes its signals for whoever runs the tool: they name our environment
# variables and talk about its own sources. A visitor gets a plain sentence.
# The exact string stays in rem_runs.bundle and is logged once per run.
_INTERNAL_SIGNALS = (
    ("scrapecreators_api_key", "sig_no_channel"),
    ("api_key not set", "sig_no_channel"),
    ("api key not set", "sig_no_channel"),
    ("not set", "sig_no_channel"),
    ("ad library was shut down", "sig_reddit_closed"),
    ("no global ad library", "sig_tiktok"),
)

# The same signals, said in Arabic. REM reports in English; the Arabic page
# must read in Arabic. Every entry restates the English line above it, nothing
# is added, and anything not listed here is shown as REM wrote it.
_AR_SIGNAL_EXACT = {
    "No account linked from the site": "مفيش حساب مربوط من الموقع",
    "llms.txt published": "فيه ملف llms.txt منشور",
    "No founder names found": "مفيش أسماء مؤسسين ظاهرة",
    "No Hacker News submissions of the domain": "مفيش مشاركات على Hacker News للدومين",
    "No App Store / Play app found": "مفيش تطبيق على App Store أو Play",
    "No email tool visible client-side (most run server-side)":
        "مفيش أداة إيميل ظاهرة في الصفحة (معظمها بيشتغل من السيرفر)",
    "No affiliate program found": "مفيش برنامج أفلييت ظاهر",
    "Self-serve only": "خدمة ذاتية بس، مفيش فريق بيع",
    "No iOS app found for this company, so Apple Search Ads were not checked":
        "مفيش تطبيق iOS للشركة، فإعلانات Apple Search Ads متفحصتش",
    "Linked channels: none found": "قنوات مربوطة: مفيش",
    "No ad pixels detected on homepage (or loaded server-side)":
        "مفيش بيكسلات إعلانات في الصفحة (أو بتحمّل من السيرفر)",
    "About/team page": "صفحة عن الشركة/الفريق",
    "Monetization: no public pricing found": "الربح: مفيش أسعار معلنة",
    "AI-search stance: has llms.txt; no AI bots blocked":
        "موقفه من البحث بالـAI: فيه llms.txt ومفيش بلوك لبوتات الـAI",
}

_AR_SIGNAL_RULES = (
    (r"^(\d+) indexed URLs, (\d+) programmatic families, (\d+) content updates/90d$",
     "{0} لينك مفهرس، {1} عائلة صفحات مبرمجة، {2} تحديث محتوى في ٩٠ يوم"),
    (r"^Sitemap: (\d+) URLs, (\d+) programmatic page families, "
     r"(\d+) content updates in 90d$",
     "السايت ماب: {0} لينك، {1} عائلة صفحات مبرمجة، {2} تحديث محتوى في ٩٠ يوم"),
    (r"^Marketing stack: (.+)$", "أدوات التسويق: {0}"),
    (r"^Key pages found: (.+)$", "صفحات مهمة: {0}"),
    (r"^Homepage positioning: (.+)$", "تموضع الصفحة: {0}"),
    (r"^Homepage history: first archived (\S+), (\d+) monthly snapshots$",
     "تاريخ الصفحة: أول أرشفة {0}، {1} نسخة شهرية"),
)


def _signal(raw: str, c: dict, lang: str = "en") -> str:
    """What a visitor reads where REM put its own wording."""
    text = raw or ""
    low = text.lower()
    for needle, key in _INTERNAL_SIGNALS:
        if needle in low:
            return c[key]
    if lang != "ar":
        return text
    if text in _AR_SIGNAL_EXACT:
        return _AR_SIGNAL_EXACT[text]
    for pattern, tpl in _AR_SIGNAL_RULES:
        m = re.match(pattern, text)
        if m:
            return tpl.format(*m.groups())
    return text


STYLE = """
body{font-family:var(--font-ui);margin:0;background:var(--page);color:var(--text);
  padding:var(--p-space-5);line-height:var(--lh-body)}
.wrap{max-width:1000px;margin:0 auto}
h1{font-size:var(--fs-24);margin:0 0 var(--p-space-1)}
h2{font-size:var(--fs-20);margin:var(--p-space-6) 0 var(--p-space-1)}
p{margin:var(--p-space-1) 0}
.muted{color:var(--text-muted);font-size:var(--fs-14)}
a{color:var(--accent)}
table{width:100%;border-collapse:collapse;margin:var(--p-space-3) 0;table-layout:fixed}
th,td{padding:var(--p-space-2);border-bottom:1px solid var(--line);text-align:start;
  font-size:var(--fs-14);vertical-align:top;overflow-wrap:anywhere}
th{color:var(--text-muted);font-weight:var(--weight-title);font-size:var(--fs-13)}
form{display:flex;gap:var(--p-space-2);margin:var(--p-space-4) 0;flex-wrap:wrap}
input[type=text]{flex:1;min-width:220px;padding:var(--p-space-2) var(--p-space-3);
  border-radius:var(--p-radius-input);border:1px solid var(--line);
  background:var(--surface);color:var(--text);font-size:var(--fs-15);font-family:var(--font-ui)}
button{padding:var(--p-space-2) var(--p-space-4);border:0;border-radius:var(--p-radius-input);
  background:var(--accent);color:var(--on-accent);font-weight:var(--weight-strong);
  font-size:var(--fs-15);cursor:pointer;font-family:var(--font-ui)}
button:hover{background:var(--accent-hover)}
.pill{display:inline-block;padding:1px var(--p-space-2);border-radius:var(--p-radius-pill);
  background:var(--surface-2)}
.ok{color:var(--ok-ink)} .mid{color:var(--warn-ink)} .dim{color:var(--text-muted)}
.unk{color:var(--info-ink)} .bad{color:var(--danger-ink)}
ul{padding-inline-start:var(--p-space-4)} li{margin:var(--p-space-1) 0}
/* One narrow-width rule for the three tables: below 600px a row becomes a
   block, because three equal columns at 360px left the signal text one word
   per line. No !important, no second rule overriding an earlier one. */
@media (max-width:600px){
  table,tbody,tr,td{display:block;width:auto}
  table tr:first-child{display:none}
  thead{display:none}
  tr{padding:var(--p-space-3) 0;border-bottom:1px solid var(--line)}
  td{border:0;padding:2px 0;font-size:var(--fs-14)}
  td:before{content:attr(data-l);display:block;color:var(--text-muted);font-size:var(--fs-12)}
}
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
        if row.status == "done":
            internal = [ch.get("signal", "") for ch in (row.scorecard or [])
                        if _signal(ch.get("signal", ""), COPY["en"]) != ch.get("signal", "")]
            if internal:
                log.info("rem %s: %d internal signals masked on the page: %s",
                         row.domain, len(internal), " | ".join(internal)[:400])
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
    authlimit.rem_record(f"rem:{project.user_id or 'anon'}")
    threading.Thread(target=_collect_into, args=(row.id,), daemon=True).start()
    return RedirectResponse(f"{base}?run={row.id}", status_code=303)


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
    parts.append("<link rel='stylesheet' href='/static/tokens.css?v=%s'>" % _esc(asset_v()))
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

        if row.scorecard:
            parts.append("<h2>%s</h2><table><tr><th>%s</th><th>%s</th><th>%s</th></tr>"
                         % (_esc(c["channels"]), _esc(c["channel"]),
                            _esc(c["status"]), _esc(c["signal"])))
            for ch in row.scorecard:
                key = ch.get("channel", "")
                st = ch.get("status", "")
                parts.append("<tr><td data-l='%s'>%s</td>"
                             "<td data-l='%s' class='%s'>%s</td>"
                             "<td data-l='%s'>%s</td></tr>"
                             % (_esc(c["channel"]), _esc(_label(key, i)),
                                _esc(c["status"]), STATUS_CLASS.get(st, "dim"),
                                _esc(STATUS_LABELS.get(st, (st, st))[i]),
                                _esc(c["signal"]), _esc(_signal(ch.get("signal", ""), c, lang))))
            parts.append("</table>")

        ev = (row.bundle or {}).get("evidence") or []
        if ev:
            parts.append("<h2>%s</h2><table><tr><th>#</th><th>%s</th><th>%s</th></tr>"
                         % (_esc(c["evidence"]), _esc(c["source"]), _esc(c["item"])))
            for item in ev:
                parts.append(
                    "<tr><td data-l='#'>%s</td><td data-l='%s'>%s</td>"
                    "<td data-l='%s'><a href='%s' target='_blank' rel='noopener'>%s</a></td></tr>"
                    % (_esc(item.get("id", "")), _esc(c["source"]),
                       _esc(_label(item.get("source", ""), i)), _esc(c["item"]),
                       _esc(item.get("url", "")), _esc(_signal(item.get("title", ""), c, lang)))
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
                parts.append("<tr><td data-l='%s'>%s</td><td data-l='%s'>%s</td>"
                             "<td data-l='%s'><a href='%s' target='_blank' rel='noopener'>%s</a></td></tr>"
                             % (_esc(c["channel"]), _esc(_label(u.get("channel", ""), i)),
                                _esc(c["reason"]), _esc(_signal(u.get("reason", ""), c, lang)),
                                _esc(c["manual"]), _esc(link), _esc(c["manual"])))
            parts.append("</table>")

    if len(runs) > 1:
        parts.append("<h2>%s</h2><ul>" % _esc(c["runs"]))
        for r in runs:
            parts.append("<li><a href='/projects/%d/competitors?run=%d'>%s</a> — %s</li>"
                         % (project.id, r.id, _esc(r.domain), _esc(r.status)))
        parts.append("</ul>")

    parts.append("</div></body></html>")
    return "".join(parts)

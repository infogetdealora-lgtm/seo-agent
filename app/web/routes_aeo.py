"""AEO/GEO readiness page for a project (GEO plan, items 2-3).

Two routes: a JSON endpoint an agent or the dashboard can consume, and a
standalone page. Nothing here touches the report screens, the scan
animation or any existing template: the page is self-contained and the
link to it is added by hand in the project page (see MERGE.md).

Data comes from two places: the crawl we already have (which pages to probe)
and a live read of robots.txt / llms.txt / the home page. No new table, no
migration, no background job.
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from sqlalchemy.orm import Session

from app.core.geo import aeo_score, crawlers, score as geo_score
from app.db.models import CrawlRun, Issue, Page
from app.db.session import get_db
from .routes import lang_of, owned_project, require_user

router = APIRouter()

COPY = {
    "ar": {
        "title": "جاهزية AEO/GEO",
        "lead": "هل محركات الإجابات تقدر توصل لموقعك وتقتبسه؟ النتيجة من 100.",
        "cats": "التفصيل",
        "issues": "الإصلاحات",
        "blocked": "زواحف مقفولة",
        "none": "مفيش",
        "llms": "llms.txt",
        "present": "موجود",
        "missing": "مفقود",
        "severity": {"high": "خطير", "mid": "متوسط", "low": "بسيط"},
        "rerun": "افحص تاني",
    },
    "en": {
        "title": "AEO/GEO readiness",
        "lead": "Can answer engines reach and quote this site? Score out of 100.",
        "cats": "Breakdown",
        "issues": "Fixes",
        "blocked": "Blocked bots",
        "none": "none",
        "llms": "llms.txt",
        "present": "present",
        "missing": "missing",
        "severity": {"high": "high", "mid": "medium", "low": "low"},
        "rerun": "Re-check",
    },
}


def _probe_paths(db: Session, pid: int) -> list:
    """A few real content URLs from the latest crawl, so the robots check is
    about the pages that matter, not only the home page."""
    run = (db.query(CrawlRun).filter_by(project_id=pid, status="done")
           .order_by(CrawlRun.id.desc()).first())
    if not run:
        return ["/"]
    rows = (db.query(Page)
            .filter(Page.crawl_run_id == run.id, Page.status_code == 200)
            .order_by(Page.word_count.desc()).limit(6).all())
    paths = ["/"]
    for row in rows:
        url = row.final_url or row.url or ""
        path = "/" + url.split("://", 1)[-1].split("/", 1)[-1] if "://" in url else url
        if path.startswith("/") and path not in paths:
            paths.append(path)
    return paths[:6]


def audit(db: Session, project) -> dict:
    base = (project.base_url or "").strip()
    access = crawlers.audit_access(base, paths=_probe_paths(db, project.id))
    home = crawlers.default_fetch(base.rstrip("/") + "/")
    page = aeo_score.extract(home.get("text", ""))
    result = aeo_score.score(access, page)
    return {"project": {"id": project.id, "name": project.name,
                        "base_url": base},
            "access": access, "page": {k: v for k, v in page.items()
                                       if k != "paragraphs"},
            "result": result}


@router.get("/projects/{pid}/aeo.json")
def aeo_json(request: Request, pid: int, db: Session = Depends(get_db)):
    redir = require_user(request)
    if redir:
        return redir
    project = owned_project(db, pid, request)
    if not project:
        return JSONResponse({"error": "not_found"}, status_code=404)
    return JSONResponse(audit(db, project))


BAND_KEYS = ((80, "strong"), (60, "medium"), (40, "weak"))


def _band_key(value: float) -> str:
    for floor, key in BAND_KEYS:
        if value >= floor:
            return key
    return "critical"


def geo_raw(db: Session, pid: int) -> dict | None:
    """The unified GEO score for the latest finished crawl, or None.

    `failed` comes from the crawl's own issues. `ran` is every registered check,
    minus the visual ones when that phase left no evidence at all - a pillar
    whose checks never ran must read "not measured", not zero.
    """
    from app.core.audit.base import REGISTRY
    from app.core.visual.checks import VISUAL_IDS
    run = (db.query(CrawlRun).filter_by(project_id=pid, status="done")
           .order_by(CrawlRun.id.desc()).first())
    if not run:
        return None
    rows = (db.query(Issue.check_id).filter_by(crawl_run_id=run.id).distinct().all())
    failed = {r[0] for r in rows}
    ran = set(REGISTRY)
    if not (failed & set(VISUAL_IDS)):
        # the browser phase may still have run clean, but nothing in the crawl
        # proves it did: keep those pillars unmeasured rather than guessing
        ran -= set(VISUAL_IDS)
    return geo_score.score(run_checks=ran, failed_checks=failed)


def geo_for_ui(db: Session, pid: int, lang: str = "ar") -> dict:
    """The same score, shaped for the dashboard card in the page's language.

    A pillar with no measurement keeps `measured: False` and gets no band: the
    template prints «مش مقاسة» / "Not measured" there instead of a zero, so the
    card never turns missing evidence into a bad grade (parent, 2026-12-06).
    """
    from app import i18n
    raw = geo_raw(db, pid)
    if raw is None:
        return {"available": False, "note": i18n.t("geo.empty", lang)}
    pillars = []
    for p in raw["pillars"]:
        measured = bool(p.get("measured"))
        pillars.append({
            "id": p["id"],
            "title": i18n.t("geo.pillar." + p["id"], lang),
            "measured": measured,
            "score": p["score"],
            "band": _band_key(p["score"]) if measured else None,
            "failed": p.get("failed") or [],
        })
    total = raw.get("score")
    return {
        "available": total is not None,
        "score": total,
        "band": _band_key(total) if total is not None else None,
        "coverage_pct": round((raw.get("coverage") or 0) * 100),
        "pillars": pillars,
        "gaps": [i18n.t("geo.gap." + k, lang) for k in raw.get("unmeasured_keys", [])],
        "unmeasured_count": sum(1 for p in pillars if not p["measured"]),
        "note": i18n.t("geo.note", lang),
    }


@router.get("/projects/{pid}/geo-score.json")
def geo_score_json(request: Request, pid: int, db: Session = Depends(get_db)):
    """The unified GEO score for the latest finished crawl (R139).

    `failed` comes from the crawl's own issues. `run` is every registered
    check, minus the visual ones when that phase left no evidence at all -
    a pillar whose checks never ran must read "not measured", not zero.
    """
    redir = require_user(request)
    if redir:
        return redir
    project = owned_project(db, pid, request)
    if not project:
        return JSONResponse({"error": "not_found"}, status_code=404)
    raw = geo_raw(db, pid)
    if raw is None:
        return JSONResponse({"error": "no_crawl"}, status_code=404)
    return JSONResponse(raw)


@router.get("/projects/{pid}/claims.json")
def claims_json(request: Request, pid: int, db: Session = Depends(get_db)):
    """Sentences with a verifiable claim, for a human to review (R235).

    No verdict, no model: the page text is collected at crawl time and returned
    grouped by page. A page crawled before the signal existed is counted as
    unmeasured, never as clean.
    """
    redir = require_user(request)
    if redir:
        return redir
    project = owned_project(db, pid, request)
    if not project:
        return JSONResponse({"error": "not_found"}, status_code=404)
    run = (db.query(CrawlRun).filter_by(project_id=pid, status="done")
           .order_by(CrawlRun.id.desc()).first())
    if not run:
        return JSONResponse({"error": "no_crawl"}, status_code=404)
    from app.core import claims as claims_mod
    pages = db.query(Page).filter_by(crawl_run_id=run.id).all()
    return JSONResponse(claims_mod.summarise(pages))


@router.get("/projects/{pid}/aeo", response_class=HTMLResponse)
def aeo_page(request: Request, pid: int, db: Session = Depends(get_db)):
    redir = require_user(request)
    if redir:
        return redir
    project = owned_project(db, pid, request)
    if not project:
        return RedirectResponse("/?notice=not_found", status_code=303)
    lang = lang_of(request) if lang_of(request) in COPY else "ar"
    data = audit(db, project)
    return HTMLResponse(_html(data, COPY[lang], lang))


def _html(data: dict, c: dict, lang: str) -> str:
    r = data["result"]
    dir_attr = "rtl" if lang == "ar" else "ltr"
    blocked = [b["agent"] for b in data["access"]["bots"]
               if b["state"] in ("blocked", "partial")]
    rows = "".join(
        f'<tr><td>{x["label"]}</td><td>{x["score"]}</td><td>{x["weight"]}%</td></tr>'
        for x in r["categories"])
    issues = "".join(
        f'<li class="s-{i["severity"]}"><b>{c["severity"][i["severity"]]}</b> '
        f'{i["title"]}<br><span>{i["fix"]}</span></li>'
        for i in r["issues"])
    llms = data["access"]["llms"]
    return f"""<!doctype html><html lang="{lang}" dir="{dir_attr}"><head>
<meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{c["title"]} — {data["project"]["name"]}</title>
<style>
 body{{font-family:system-ui,-apple-system,"Segoe UI",Tahoma,sans-serif;margin:0;
   background:#0f1020;color:#f2f1fa;padding:24px;line-height:1.7}}
 .wrap{{max-width:860px;margin:0 auto}}
 .score{{font-size:56px;font-weight:800;color:#f5c451}}
 table{{width:100%;border-collapse:collapse;margin:12px 0}}
 td{{padding:8px 10px;border-bottom:1px solid #2a2b45}}
 ul{{padding-inline-start:18px}} li{{margin:10px 0}}
 .s-high b{{color:#ff7a7a}} .s-mid b{{color:#f5c451}} .s-low b{{color:#9aa0ff}}
 span{{color:#b9b8cf;font-size:14px}}
 .pill{{display:inline-block;padding:2px 10px;border-radius:999px;background:#22233c;margin-inline-end:6px}}
</style></head><body><div class="wrap">
<h1>{c["title"]}</h1>
<p>{c["lead"]}</p>
<div class="score">{r["score"]}<span style="font-size:18px">/100 — {r["grade"]}</span></div>
<p>{c["blocked"]}: {"، ".join(blocked) if blocked else c["none"]} &nbsp;|&nbsp;
{c["llms"]}: {c["present"] if llms["present"] else c["missing"]}
({llms["bytes"]} B)</p>
<h2>{c["cats"]}</h2><table>{"".join(f"<tr><td>{x['label']}</td><td>{x['score']}</td><td>{x['weight']}%</td></tr>" for x in r["categories"])}</table>
<h2>{c["issues"]} ({len(r["issues"])})</h2><ul>{issues}</ul>
<p><a style="color:#f5c451" href="?">{c["rerun"]}</a></p>
</div></body></html>"""

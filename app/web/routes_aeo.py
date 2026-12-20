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

from app.core.aeo import accuracy as accuracy_mod
from app.core.aeo import fixes as fixes_mod
from app.core.aeo import score as vis_score
from app.core.geo import aeo_score, crawlers, score as geo_score
from app.db.models import (AeoAnswer, AeoClaim, AeoQuestion, AeoScore, CrawlRun,
                           Issue, Page, Project)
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
        "none": "لا شيء",
        "llms": "llms.txt",
        "present": "موجود",
        "missing": "مفقود",
        "severity": {"high": "خطير", "mid": "متوسط", "low": "بسيط"},
        "rerun": "أعد الفحص",
        "vis": "ظهورك في إجابات الذكاء الاصطناعي",
        "vis_lead": "الأرقام من آخر قياس لأسئلة المشترين. كل رقم بجانبه المقام الذي قيس عليه.",
        "vis_none": "لا يوجد قياس بعد لإجابات الذكاء الاصطناعي على هذا المشروع — الرقم ليس صفرًا، بل غير مقاس.",
        "vis_answers": "إجابة",
        "vis_mention": "نسبة الذكر",
        "vis_cite": "نسبة الاقتباس",
        "vis_rec": "نسبة الترشيح",
        "vis_pos": "متوسط الترتيب",
        "vis_sov": "حصة الصوت",
        "vis_of": "من",
        "vis_fixes": "إصلاحات من الإجابات",
        "vis_evidence": "الدليل",
        # OpenAEO layer (item 63) — neutral Gulf fusha, no colloquial.
        "vis_nobody": "أسئلة لا يُرشَّح فيها أحد",
        "vis_nobody_lead": "المحرك جاوب على السؤال من غير ما يرشّح أي علامة. هذه أسهل مداخل الترجيح: لا منافس فيها.",
        "vis_untracked": "أسماء تتكرر ولست تتابعها",
        "vis_untracked_lead": "أسماء ظهرت في الإجابات وليست في قائمة المتابعة. مرشّحة للمراجعة، ومعها الجملة التي وردت فيها.",
        "acc": "دقة كلام الذكاء الاصطناعي عننا",
        "acc_lead": "كل رقم أو سعر أو «مجاني» قالته الإجابات عننا، مقارن بنص موقعنا الحقيقي.",
        "acc_none": "لسه ما اتقاسش — محتاج جولة إجابات الأول.",
        "plan": "خطة الإصلاح المرتبة",
        "plan_lead": "مرتبة بالأغلى تكلفة الأول. كل بند جانبه الدليل اللي جابه: ادعاء من إجابة، أو سؤال، أو فحص موقع.",
        "plan_none": "مفيش بنود إصلاح مفتوحة في آخر قياس.",
        "plan_evidence": "الدليل",
        "acc_ratio": "الادعاءات المطابقة للموقع",
        "acc_unmatched": "ادعاءات مش موجودة على الموقع",
        "acc_missing": "مش موجودة في نص الموقع — تصحيحها مطلوب.",
        "vis_no_pos": "غير ظاهرين",
        "fix_not_mentioned": "الإجابة لم تذكر اسمنا: المحتوى الذي يجيب على هذا السؤال ناقص أو غير مقروء.",
        "fix_not_cited": "ذُكرنا دون رابط: نحتاج صفحة مرجعية تُقتبس.",
        "fix_not_recommended": "ذُكرنا في مقارنة لا ترشيح: تحتاج صفحة مقارنة بحجة واضحة.",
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
        "vis": "Your presence in AI answers",
        "vis_lead": "Numbers from the latest measurement of buyer questions. Every number carries its denominator.",
        "vis_none": "No AI-answer measurement for this project yet - the number is not zero, it is unmeasured.",
        "vis_answers": "answers",
        "vis_mention": "Mention rate",
        "vis_cite": "Citation rate",
        "vis_rec": "Recommendation rate",
        "vis_pos": "Average position",
        "vis_sov": "Share of voice",
        "vis_of": "of",
        "vis_fixes": "Fixes from the answers",
        "vis_evidence": "Evidence",
        "vis_nobody": "Questions where nobody is recommended",
        "vis_nobody_lead": "The model answered without recommending any brand. These are the cheapest openings: no competitor holds them.",
        "vis_untracked": "Names repeated that you do not track",
        "vis_untracked_lead": "Names that appear in the answers and are not on the tracked list. Candidates for a human to confirm, each with the sentence it came from.",
        "acc": "How accurate the AI is about us",
        "acc_lead": "Every price, number or \"free\" an answer said about us, checked against our own site text.",
        "acc_none": "Not measured yet — it needs one answers run first.",
        "plan": "Ranked fix plan",
        "plan_lead": "Most costly first. Every item carries the evidence it came from: a claim in an answer, a question, or a site check.",
        "plan_none": "No open fixes in the last measurement.",
        "plan_evidence": "Evidence",
        "acc_ratio": "Claims that match the site",
        "acc_unmatched": "Claims the site does not carry",
        "acc_missing": "Not found in the site text — this one needs fixing.",
        "vis_no_pos": "not named",
        "fix_not_mentioned": "The answer never named us: the content answering this question is missing or unreadable.",
        "fix_not_cited": "Named but not linked: it needs a reference page an engine can cite.",
        "fix_not_recommended": "Named in a comparison, not a recommendation: it needs a comparison page with a clear argument.",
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


def visibility_raw(db: Session, pid: int) -> dict | None:
    """The latest AI-visibility measurement for a project, or None.

    Rows come from `aeo_scores`, written by the phase-2 runner; the question and
    the answer are joined back in so every number can show the sentence it came
    from. No rows means None - the screen then says "not measured" instead of
    printing zeros, the same rule as the GEO card.
    """
    last = (db.query(AeoScore).filter_by(project_id=pid)
            .order_by(AeoScore.id.desc()).first())
    if last is None:
        return None
    run_id = last.run_id or ""
    scores = (db.query(AeoScore).filter_by(project_id=pid, run_id=run_id)
              .order_by(AeoScore.id).all())
    if not scores:
        return None
    answer_ids = [s.answer_id for s in scores]
    answers = {a.id: a for a in db.query(AeoAnswer)
               .filter(AeoAnswer.id.in_(answer_ids)).all()}
    questions = {q.id: q for q in db.query(AeoQuestion)
                 .filter(AeoQuestion.project_id == pid).all()}
    rows = []
    for s in scores:
        a = answers.get(s.answer_id)
        q = questions.get(a.question_id) if a else None
        rows.append({
            "answer_id": s.answer_id,
            "question": q.text if q else "",
            "qid": q.qid if q else "",
            "provider": a.provider if a else "",
            "model": a.model if a else "",
            "mentioned": bool(s.mentioned),
            "cited": bool(s.cited),
            "recommended": bool(s.recommended),
            "position": s.position,
            "competitors_named": s.competitors or [],  # key aggregate() reads
            "nobody": bool(s.nobody),
            "evidence": s.evidence or "",
            "empty": bool(a.empty) if a else False,
        })
    project = db.query(Project).filter_by(id=pid).first()
    brand = (project.name if project else "") or ""
    return {"run_id": run_id, "brand": brand, "rows": rows,
            "aggregate": vis_score.aggregate(rows, brand)}


def visibility_for_ui(db: Session, pid: int) -> dict:
    """The aggregate plus the fix list, each fix carrying its question."""
    raw = visibility_raw(db, pid)
    if raw is None:
        return {"available": False}
    agg = raw["aggregate"]
    fixes = []
    for r in raw["rows"]:
        if not r["mentioned"]:
            fixes.append({"kind": "not_mentioned", "qid": r["qid"],
                          "question": r["question"]})
        elif not r["cited"]:
            fixes.append({"kind": "not_cited", "qid": r["qid"],
                          "question": r["question"]})
        elif not r["recommended"]:
            fixes.append({"kind": "not_recommended", "qid": r["qid"],
                          "question": r["question"]})
    return {
        "available": True,
        "run_id": raw["run_id"],
        "brand": raw["brand"],
        "answers": agg["answers"],
        "mention_rate": agg["mention_rate"],
        "citation_rate": agg["citation_rate"],
        "recommendation_rate": agg["recommendation_rate"],
        "avg_position": agg["avg_position"],
        "share_of_voice": agg["share_of_voice"],
        "nobody_recommended": agg["nobody_recommended"],
        "fixes": fixes,
        "evidence": [r for r in raw["rows"] if r["evidence"]][:10],
        # OpenAEO layer (item 63): the two outputs the method prints and this
        # screen did not — open questions nobody is recommended for, and names
        # the answers keep repeating that we do not track.
        "nobody_list": vis_score.nobody_questions(raw["rows"]),
        "untracked": vis_score.untracked_candidates(raw["rows"], raw["brand"], []),
    }


def accuracy_for_ui(db: Session, pid: int) -> dict:
    """Do the answers' claims about us match our own site? (OpenAEO step 4)

    Reads the stored AeoClaim rows: the ratio is matched ÷ claims made, and the
    unmatched claims are listed with the answer they came from so the fix has a
    target. No rows means "not measured", never a clean 100%.
    """
    rows = (db.query(AeoClaim).filter_by(project_id=pid)
            .order_by(AeoClaim.id.desc()).limit(200).all())
    if not rows:
        return {"available": False}
    agg = accuracy_mod.summary(rows)
    unmatched = [{"claim": r.claim, "answer_id": r.answer_id}
                 for r in rows if not r.matched][:10]
    return {"available": True, "run_id": rows[0].run_id or "",
            "claims": agg["claims"], "matched": agg["matched"],
            "accuracy": agg["accuracy"], "unmatched": unmatched}


@router.get("/projects/{pid}/visibility.json")
def visibility_json(request: Request, pid: int, db: Session = Depends(get_db)):
    """The AI-visibility numbers, each with its denominator (phase 2, item F)."""
    redir = require_user(request)
    if redir:
        return redir
    project = owned_project(db, pid, request)
    if not project:
        return JSONResponse({"error": "not_found"}, status_code=404)
    data = visibility_for_ui(db, pid)
    if not data["available"]:
        return JSONResponse({"error": "not_measured"}, status_code=404)
    return JSONResponse(data)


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
    data["visibility"] = visibility_for_ui(db, pid)
    data["accuracy"] = accuracy_for_ui(db, pid)
    data["plan"] = fixes_mod.for_ui(site=data["result"], access=data["access"],
                                    visibility=data["visibility"],
                                    accuracy=data["accuracy"])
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
    vis = data.get("visibility") or {"available": False}
    if not vis.get("available"):
        # The OpenAEO sections keep their place on screen with an empty state:
        # a layer a person cannot see is a layer that does not exist for them.
        # The sentences are the ones already on this page, not new copy.
        vis_html = (f'<h2>{c["vis"]}</h2><p>{c["vis_none"]}</p>'
                    f'<h2>{c["vis_nobody"]}</h2><p>{c["vis_nobody_lead"]}</p>'
                    f'<p>{c["acc_none"]}</p>'
                    f'<h2>{c["vis_untracked"]}</h2><p>{c["vis_untracked_lead"]}</p>'
                    f'<p>{c["acc_none"]}</p>')
    else:
        n = vis["answers"]
        pos = vis["avg_position"]
        metrics = [
            (c["vis_mention"], f'{vis["mention_rate"]}%', f'{c["vis_of"]} {n} {c["vis_answers"]}'),
            (c["vis_cite"], f'{vis["citation_rate"]}%', f'{c["vis_of"]} {n} {c["vis_answers"]}'),
            (c["vis_rec"], f'{vis["recommendation_rate"]}%', f'{c["vis_of"]} {n} {c["vis_answers"]}'),
            (c["vis_pos"], (f'{pos}' if pos else c["vis_no_pos"]),
             f'{c["vis_of"]} {n} {c["vis_answers"]}'),
            (c["vis_sov"], f'{vis["share_of_voice"]}%', f'{c["vis_of"]} {n} {c["vis_answers"]}'),
        ]
        cards = "".join(
            f'<div class="card"><b>{v}</b><span>{k}</span><em>{d}</em></div>'
            for k, v, d in metrics)
        fixes = "".join(
            f'<li class="s-mid"><b>{c["fix_" + f["kind"]]}</b><br>'
            f'<span>{f["question"]}</span></li>'
            for f in vis["fixes"])
        fixes_html = (f'<h2>{c["vis_fixes"]} ({len(vis["fixes"])})</h2><ul>{fixes}</ul>'
                      if vis["fixes"] else "")
        ev = "".join(
            f'<li><span>{e["question"]}</span><br>«{e["evidence"]}»</li>'
            for e in vis["evidence"])
        ev_html = (f'<h2>{c["vis_evidence"]}</h2><ul>{ev}</ul>' if ev else "")
        # OpenAEO layer (item 63): the questions where AI recommends nobody —
        # an opening we can take — and the names it keeps repeating that we do
        # not track, each with the sentence it came from.
        _nb = vis.get("nobody_list") or []
        _nbi = "".join(f'<li class="s-mid"><span>{q["question"]}</span></li>'
                       for q in _nb)
        nobody_html = (f'<h2>{c["vis_nobody"]} ({len(_nb)})</h2>'
                       f'<p>{c["vis_nobody_lead"]}</p>'
                       + (f'<ul>{_nbi}</ul>' if _nb else ""))
        _ut = vis.get("untracked") or []
        _uti = "".join(
            f'<li><b>{u["name"]}</b> <em>({u["count"]})</em><br>'
            f'<span>«{u["evidence"]}»</span></li>' for u in _ut)
        untracked_html = (f'<h2>{c["vis_untracked"]} ({len(_ut)})</h2>'
                          f'<p>{c["vis_untracked_lead"]}</p>'
                          + (f'<ul>{_uti}</ul>' if _ut else ""))
        vis_html = (f'<h2>{c["vis"]}</h2><p>{c["vis_lead"]}</p>'
                    f'<div class="grid">{cards}</div>{fixes_html}'
                    f'{nobody_html}{untracked_html}{ev_html}')
    acc = data.get("accuracy") or {"available": False}
    if not acc.get("available"):
        acc_html = f'<h2>{c["acc"]}</h2><p>{c["acc_none"]}</p>'
    else:
        pct = "—" if acc["accuracy"] is None else f'{round(acc["accuracy"] * 100)}%'
        items = "".join(
            f'<li class="s-high"><b>«{u["claim"]}»</b><br>'
            f'<span>{c["acc_missing"]}</span></li>'
            for u in acc["unmatched"])
        acc_html = (f'<h2>{c["acc"]}</h2><p>{c["acc_lead"]}</p>'
                    f'<div class="grid"><div class="card"><b>{pct}</b>'
                    f'<span>{c["acc_ratio"]}</span>'
                    f'<em>{acc["matched"]} {c["vis_of"]} {acc["claims"]}</em></div></div>'
                    + (f'<h2>{c["acc_unmatched"]} ({len(acc["unmatched"])})</h2>'
                       f'<ul>{items}</ul>' if acc["unmatched"] else ""))
    plan = data.get("plan") or {"count": 0, "items": []}
    if plan["items"]:
        rows = "".join(
            f'<li class="s-mid"><b>{f["rank"]}. {f["title"][lang]}</b><br>'
            f'<span>{f["action"][lang]}</span><br>'
            f'<em style="font-size:12px;color:#8f8fa8;font-style:normal">'
            f'{c["plan_evidence"]}: {f["evidence"][0]["type"]} '
            f'{f["evidence"][0]["ref"]}</em></li>'
            for f in plan["items"])
        plan_html = (f'<h2>{c["plan"]} ({plan["count"]})</h2>'
                     f'<p>{c["plan_lead"]}</p><ol>{rows}</ol>')
    else:
        plan_html = f'<h2>{c["plan"]}</h2><p>{c["plan_none"]}</p>'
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
 .grid{{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:10px;margin:12px 0}}
 .card{{background:#181933;border:1px solid #2a2b45;border-radius:12px;padding:12px}}
 .card b{{display:block;font-size:26px;color:#f5c451}}
 .card span{{display:block;font-size:13px;color:#cfcee4}}
 .card em{{display:block;font-size:12px;color:#8f8fa8;font-style:normal}}
</style></head><body><div class="wrap">
<h1>{c["title"]}</h1>
<p>{c["lead"]}</p>
<div class="score">{r["score"]}<span style="font-size:18px">/100 — {r["grade"]}</span></div>
<p>{c["blocked"]}: {"، ".join(blocked) if blocked else c["none"]} &nbsp;|&nbsp;
{c["llms"]}: {c["present"] if llms["present"] else c["missing"]}
({llms["bytes"]} B)</p>
<h2>{c["cats"]}</h2><table>{"".join(f"<tr><td>{x['label']}</td><td>{x['score']}</td><td>{x['weight']}%</td></tr>" for x in r["categories"])}</table>
<h2>{c["issues"]} ({len(r["issues"])})</h2><ul>{issues}</ul>
{vis_html}
{acc_html}
{plan_html}
<p><a style="color:#f5c451" href="?">{c["rerun"]}</a></p>
</div></body></html>"""

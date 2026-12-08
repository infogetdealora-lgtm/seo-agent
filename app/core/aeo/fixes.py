"""OpenAEO step 8: one ranked fix list, and every fix carries its evidence.

Three sources feed it: what the AI answers did wrong (never named us, named us
without a link, named us without recommending us), what they got wrong about
us (a price or a "free" the site does not carry), and what the site check found
(a blocked bot, a missing llms.txt, a check that failed). Each fix keeps the
answer id or the check id it came from, so nothing here is a bare verdict.

Ranking is deterministic and lives in `rank()`, which takes plain dicts and
touches no database - the route passes in what it already computed.
"""
from __future__ import annotations

# How much each kind of finding costs the project. A wrong price in an AI
# answer is the worst one: a buyer reads it as our price.
WEIGHTS = {
    "wrong_claim": 100,
    "bot_blocked": 90,
    "site_high": 80,
    "not_mentioned": 70,
    "llms_missing": 65,
    "site_mid": 55,
    "not_recommended": 45,
    "not_cited": 35,
    "site_low": 25,
}
# A plan longer than this stops being a plan.
PER_KIND = 8
MAX_FIXES = 25


def _fix(kind, title, action, evidence):
    return {"kind": kind, "score": WEIGHTS.get(kind, 10),
            "title": title, "action": action, "evidence": evidence}


def _claim_fixes(accuracy):
    out = []
    for row in (accuracy or {}).get("unmatched") or []:
        claim = row.get("claim") or ""
        out.append(_fix(
            "wrong_claim",
            {"ar": f"إجابة قالت «{claim}» وده مش موجود على الموقع",
             "en": f'An answer said "{claim}" and the site does not carry it'},
            {"ar": "اكتب الرقم أو العرض الصحيح في نص واضح على صفحة الخدمة، "
                   "وأعد جولة الإجابات بعد النشر.",
             "en": "Put the correct number or offer in plain text on the "
                   "service page, then rerun the answers pass."},
            [{"type": "claim", "ref": str(row.get("answer_id") or ""),
              "text": claim}]))
    return out


def _answer_fixes(visibility):
    out = []
    for row in (visibility or {}).get("fixes") or []:
        q = row.get("question") or ""
        qid = row.get("qid") or ""
        kind = row.get("kind") or "not_mentioned"
        if kind == "not_mentioned":
            out.append(_fix(
                kind,
                {"ar": f"إجابة على «{q}» مجابتش اسمنا خالص",
                 "en": f'An answer to "{q}" never named us'},
                {"ar": "صفحة تجيب على السؤال ده بنفس صيغته: السؤال عنوان، "
                       "وإجابة قصيرة تحته، وسكيما FAQPage.",
                 "en": "A page that answers that question in its own words: "
                       "the question as a heading, a short answer under it, "
                       "and FAQPage schema."},
                [{"type": "question", "ref": qid, "text": q}]))
        elif kind == "not_cited":
            out.append(_fix(
                kind,
                {"ar": f"«{q}»: اتذكرنا من غير ما نقتبسوا لينك لموقعنا",
                 "en": f'"{q}": we were named but no link to our site was cited'},
                {"ar": "خلّي الإجابة اللي بنقدمها فيها رقم أو تعريف واضح "
                       "يقتبسوه، مش وصف عام.",
                 "en": "Give the answer we publish a quotable fact - a number "
                       "or a one-line definition - instead of a general claim."},
                [{"type": "question", "ref": qid, "text": q}]))
        elif kind == "not_recommended":
            out.append(_fix(
                kind,
                {"ar": f"«{q}»: اتذكرنا بس مترشحناش",
                 "en": f'"{q}": we were mentioned but not recommended'},
                {"ar": "مقارنة صريحة مع البدائل اللي ظهرت في نفس الإجابة، "
                       "بمزايا وعيوب، عشان نبقى اختيار مش مجرد اسم.",
                 "en": "An explicit comparison against the alternatives named "
                       "in that same answer, with pros and cons, so we read "
                       "as a choice and not just a name."},
                [{"type": "question", "ref": qid, "text": q}]))
    return out


def _access_fixes(access):
    out = []
    for bot in (access or {}).get("bots") or []:
        state = bot.get("state")
        if state not in ("blocked", "partial"):
            continue
        name = bot.get("agent") or bot.get("operator") or ""
        out.append(_fix(
            "bot_blocked",
            {"ar": f"زاحف {name} مش قادر يقرا الموقع ({state})",
             "en": f"The {name} crawler cannot read the site ({state})"},
            {"ar": "افتح المسار في robots.txt وزوّد توكن الزاحف في قائمة "
                   "المسموح، وبعدها أعد الفحص.",
             "en": "Allow the path in robots.txt and the crawler's token in "
                   "the allow list, then rerun the check."},
            [{"type": "bot", "ref": name,
              "text": ", ".join(bot.get("blocked_paths") or []) or state}]))
    llms = (access or {}).get("llms") or {}
    if llms and llms.get("present") is False:
        out.append(_fix(
            "llms_missing",
            {"ar": "ملف llms.txt مش موجود",
             "en": "llms.txt is missing"},
            {"ar": "انشر llms.txt فيه أهم الصفحات وسطر واحد لكل صفحة "
                   "تقول هي إيه.",
             "en": "Publish llms.txt with the key pages and one line per page "
                   "saying what it is."},
            [{"type": "site", "ref": llms.get("url") or "/llms.txt",
              "text": "missing"}]))
    return out


def _site_fixes(site_result):
    out = []
    for issue in (site_result or {}).get("issues") or []:
        sev = issue.get("severity") or "low"
        kind = {"high": "site_high", "mid": "site_mid"}.get(sev, "site_low")
        text = issue.get("title") or ""
        fix = issue.get("fix") or ""
        out.append(_fix(
            kind,
            {"ar": text, "en": text},
            {"ar": fix, "en": fix},
            [{"type": "check", "ref": issue.get("check_id") or "",
              "text": sev}]))
    return out


def rank(site=None, visibility=None, accuracy=None, access=None,
         limit=MAX_FIXES):
    """The merged plan: highest cost first, evidence kept on every fix."""
    fixes = (_claim_fixes(accuracy) + _access_fixes(access)
             + _answer_fixes(visibility) + _site_fixes(site))
    seen = set()
    unique = []
    for f in fixes:
        key = (f["kind"], f["evidence"][0]["ref"] if f["evidence"] else "",
               f["title"]["ar"])
        if key in seen:
            continue
        seen.add(key)
        unique.append(f)
    per_kind = {}
    kept = []
    for f in unique:
        n = per_kind.get(f["kind"], 0)
        if n >= PER_KIND:
            continue
        per_kind[f["kind"]] = n + 1
        kept.append(f)
    kept.sort(key=lambda f: -f["score"])
    kept = kept[:limit]
    for i, f in enumerate(kept, 1):
        f["rank"] = i
    return kept


def for_ui(site=None, visibility=None, accuracy=None, access=None):
    """What the screen shows: the plan plus a count per kind."""
    plan = rank(site=site, visibility=visibility, accuracy=accuracy,
                access=access)
    counts = {}
    for f in plan:
        counts[f["kind"]] = counts.get(f["kind"], 0) + 1
    return {"count": len(plan), "counts": counts, "items": plan}

"""OpenAEO step 4: what the AI says about us, checked against our live site.

An answer that names a price, a plan or a feature is making a claim we can
verify: either the number is on the site or it is not. Unmatched claims are
the dangerous ones — a wrong price in an AI answer is a wrong price in front
of a buyer — so every claim is stored with the page it came from (or the fact
that no page carries it), never as a bare verdict.
"""
from __future__ import annotations

import re

# Currency amounts, free/freemium wording, and percentages: the three claim
# kinds that actually move a buyer. Anything vaguer is left to a human.
AMOUNT_RE = re.compile(
    r"(?P<num>\d[\d.,]{0,9})\s*(?P<unit>ريال|درهم|جنيه|دينار|\$|usd|sar|aed|egp|%|percent)",
    re.IGNORECASE)
# \b does not work on Arabic letters, so the boundaries are spelled out.
FREE_RE = re.compile(
    r"(?<![\w\u0600-\u06FF])(free|مجانية|مجاني|مجانًا|مجانا)(?![\w\u0600-\u06FF])",
    re.IGNORECASE)


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "")).strip().lower()


def _digits(value: str) -> str:
    """'1,200' -> '1200' so a thousands separator never fakes a mismatch."""
    return re.sub(r"[^\d]", "", value or "")


def extract_claims(text: str) -> list:
    """Every checkable claim in one answer: [{kind, text, needle}]."""
    claims = []
    seen = set()
    for match in AMOUNT_RE.finditer(text or ""):
        needle = _digits(match.group("num"))
        if not needle:
            continue
        key = ("amount", needle, match.group("unit").lower())
        if key in seen:
            continue
        seen.add(key)
        claims.append({"kind": "amount", "text": match.group(0).strip(),
                       "needle": needle})
    for match in FREE_RE.finditer(text or ""):
        key = ("free",)
        if key in seen:
            continue
        seen.add(key)
        claims.append({"kind": "free", "text": match.group(0).strip(),
                       "needle": "free"})
    return claims


def check_claim(claim: dict, site_text: str) -> dict:
    """Does the site carry this claim? Returns the row we store."""
    site = _norm(site_text)
    if claim["kind"] == "amount":
        matched = bool(claim["needle"]) and claim["needle"] in _digits(site)
    elif claim["kind"] == "free":
        matched = "free" in site or "مجان" in site
    else:
        matched = False
    return {
        "claim": claim["text"],
        "matched": matched,
        "detail": "" if matched else "not_found_on_site",
    }


def check_claims(claims: list, site_text: str) -> list:
    return [check_claim(c, site_text) for c in claims]


def record(db, project_id: int, run_id: str, answer_id: int, claims: list,
           site_text: str, source_url: str = "") -> list:
    """Store one row per claim so a rerun can be compared with this one."""
    from app.db.models import AeoClaim
    rows = []
    for checked in check_claims(claims, site_text):
        row = AeoClaim(project_id=project_id, run_id=run_id or "",
                       answer_id=answer_id or 0, claim=checked["claim"],
                       matched=checked["matched"], source_url=source_url or "",
                       detail=checked["detail"])
        db.add(row)
        rows.append(row)
    if rows:
        db.commit()
    return rows


def summary(rows: list) -> dict:
    """The number the report shows: matching claims ÷ claims made."""
    total = len(rows or [])
    matched = sum(1 for r in rows if getattr(r, "matched", False))
    return {"claims": total, "matched": matched,
            "accuracy": round(matched / total, 3) if total else None}

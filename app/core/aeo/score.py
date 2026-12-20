"""Score what an AI answer says about a brand.

Method ported from OpenAEO (https://github.com/wespreadjam/openaeo), MIT licence,
Copyright (c) 2026 Jam / wespreadjam contributors. Their `score_answers.py`
separates the three things people mix up; the implementation here is Zuhoor's.

The three, in order of strength:
- mentioned: the name appears anywhere in the answer;
- cited: one of our URLs appears in the answer (a link the engine can point at);
- recommended: the name sits in a recommendation, not in a "avoid" or a
  comparison aside. Only this one means the engine picked us.

Everything returns a number plus the sentence it came from, so the screen can
show the evidence next to the score.
"""
from __future__ import annotations

import re

# A numbered list item must not be cut in half: "1. Zuhoor" is one
# sentence, so a full stop that follows a digit does not end one.
SENTENCE_SPLIT = re.compile(r"(?<=[.!?؟])(?<!\d\.)\s+|\n+")
# A numbered or bulleted list item: "1. Zuhoor", "- Zuhoor", "* Zuhoor".
LIST_ITEM = re.compile(r"^\s*(?:\d+[.)]|[-*•])\s+(.*)$")
RECOMMEND_WORDS = ("recommend", "best", "top", "use", "go with", "choose",
                   "أنصح", "أفضل", "اختر", "استخدم")
NEGATIVE_WORDS = ("avoid", "not recommend", "weak", "لا أنصح", "تجنب", "ضعيف")


def _sentences(text: str) -> list[str]:
    return [s.strip() for s in SENTENCE_SPLIT.split(text or "") if s.strip()]


def _name_pattern(name: str) -> re.Pattern:
    return re.compile(re.escape(name), re.I)


def mentioned(text: str, brand: str) -> bool:
    return bool(brand) and _name_pattern(brand).search(text or "") is not None


def cited(text: str, domains: list[str]) -> list[str]:
    """Which of our domains the answer links or names as a source."""
    hits = []
    for d in domains or []:
        if not d:
            continue
        bare = d.replace("https://", "").replace("http://", "").strip("/").lower()
        if re.search(re.escape(bare), (text or "").lower()):
            hits.append(bare)
    return hits


def recommendation_sentence(text: str, brand: str) -> str:
    """The sentence that recommends us, or "" when the answer never does.

    A sentence counts when it names us and reads like a recommendation: it is a
    list item, or it carries a recommending word and no negative word. A
    sentence that names us only to compare ("Zuhoor is cheaper than X but
    weaker on Y") is not a recommendation.
    """
    if not mentioned(text, brand):
        return ""
    pat = _name_pattern(brand)
    for raw in _sentences(text):
        if not pat.search(raw):
            continue
        low = raw.lower()
        if any(w in low for w in NEGATIVE_WORDS):
            continue
        if LIST_ITEM.match(raw) or any(w in low for w in RECOMMEND_WORDS):
            return raw
    return ""


def position(text: str, brand: str, competitors: list[str]) -> int | None:
    """Where we come first in the answer, counting brands in reading order.

    1 means we are the first brand named; None means we are not in the answer.
    """
    if not mentioned(text, brand):
        return None
    names = [(m.start(), brand) for m in _name_pattern(brand).finditer(text or "")]
    for c in competitors or []:
        if not c:
            continue
        names += [(m.start(), c) for m in _name_pattern(c).finditer(text or "")]
    names.sort()
    seen: list[str] = []
    for _, name in names:
        key = name.lower()
        if key not in seen:
            seen.append(key)
    return seen.index(brand.lower()) + 1 if brand.lower() in seen else None


def score_answer(text: str, brand: str, competitors: list[str],
                 domains: list[str]) -> dict:
    """One answer in, one row of numbers and the sentence behind each out."""
    sent = recommendation_sentence(text, brand)
    named_comps = [c for c in (competitors or []) if c and mentioned(text, c)]
    return {
        "mentioned": mentioned(text, brand),
        "cited": cited(text, domains),
        "recommended": bool(sent),
        "evidence": sent,
        "position": position(text, brand, competitors),
        "competitors_named": named_comps,
        "nobody_recommended": not mentioned(text, brand) and not named_comps,
    }


def _rate(rows: list[dict], key: str) -> float:
    if not rows:
        return 0.0
    return round(sum(1 for r in rows if r.get(key)) / len(rows) * 100, 1)


def share_of_voice(rows: list[dict], brand: str) -> float:
    """Our mentions ÷ (our mentions + every competitor mention), as a percent."""
    ours = sum(1 for r in rows if r.get("mentioned"))
    theirs = sum(len(r.get("competitors_named") or []) for r in rows)
    total = ours + theirs
    return round(ours / total * 100, 1) if total else 0.0


def aggregate(rows: list[dict], brand: str) -> dict:
    """The numbers the screen shows, each with its denominator."""
    positions = [r["position"] for r in rows if r.get("position")]
    return {
        "answers": len(rows),
        "mention_rate": _rate(rows, "mentioned"),
        "citation_rate": round(
            sum(1 for r in rows if r.get("cited")) / len(rows) * 100, 1) if rows else 0.0,
        "recommendation_rate": _rate(rows, "recommended"),
        "avg_position": round(sum(positions) / len(positions), 1) if positions else None,
        "share_of_voice": share_of_voice(rows, brand),
        "nobody_recommended": sum(1 for r in rows if r.get("nobody_recommended")),
    }


# ---- OpenAEO layer (item 63, 2026-12-18) ----
# The method behind the /aeo screen is OpenAEO (MIT, github.com/wespreadjam/
# openaeo). Two of its outputs were counted but never shown, and one was
# missing: questions where the model recommends nobody, and names the answers
# keep naming that we do not track. Both are evidence-first: the sentence the
# name came from travels with it, and an untracked name is a candidate for a
# human to confirm, never a fact.
_STOP_NAMES = {
    "the", "best", "top", "and", "for", "with", "you", "your", "our", "this",
    "that", "these", "those", "google", "chatgpt", "claude", "gemini",
    "perplexity", "copilot", "amazon", "noon", "shein", "temu", "aliexpress",
    "ai", "faq", "seo", "aeo", "geo", "vs", "inc", "ltd", "llc",
    "ask", "use", "try", "get", "recommend", "code", "coupon", "coupons",
    "if", "when", "also", "but", "so", "it", "its", "they", "them", "their",
}


def nobody_questions(rows: list[dict]) -> list[dict]:
    """The questions where no brand was named at all: an open door, not a loss."""
    return [{"qid": r.get("qid", ""), "question": r.get("question", "")}
            for r in rows if r.get("nobody_recommended") or r.get("nobody")]


def untracked_candidates(rows: list[dict], brand: str,
                         competitors: list[str]) -> list[dict]:
    """Names the answers mention that are not on our tracked list.

    Conservative on purpose: Latin-script words that start a capital, three
    letters or more, not the brand, not a tracked competitor, not a chatbot or
    a marketplace. Every candidate carries the sentence it came from so a
    person can accept or drop it in one look."""
    known = {(_name_pattern(x).pattern.strip("(?i)") if False else (x or "").strip().lower())
             for x in ([brand] + list(competitors or []))}
    seen: dict[str, dict] = {}
    for r in rows:
        for sent in _sentences(r.get("evidence") or ""):
            for word in re.findall(r"[A-Za-z][A-Za-z0-9&.\-]{2,}", sent):
                key = word.strip(".-&").lower()
                if not key or key in _STOP_NAMES or key in known:
                    continue
                if not word[:1].isupper():
                    continue
                row = seen.setdefault(key, {"name": word.strip(".-&"), "count": 0,
                                            "evidence": sent.strip()[:300]})
                row["count"] += 1
    out = sorted(seen.values(), key=lambda d: -d["count"])
    return out[:8]

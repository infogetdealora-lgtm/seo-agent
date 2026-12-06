"""AEO question set: the 20-30 questions a buyer actually asks an AI.

Method ported from OpenAEO (https://github.com/wespreadjam/openaeo), MIT licence,
Copyright (c) 2026 Jam / wespreadjam contributors. Only the question-building
idea is used here; the wording, the storage and the scoring are Zuhoor's.

Rules taken from the method:
- questions are written in the buyer's words, in the language they buy in;
- they are split by intent: "best X", "alternatives to X", "X vs Y", price,
  how-to, and persona ("for a small store");
- branded questions ("is <our brand> good?") are kept but never counted in the
  score: they only feed the accuracy check, because nobody asked whether we
  recommend ourselves.
"""
from __future__ import annotations

# Intent kinds. Branded is separate on purpose: it is measured, not scored.
KINDS = ("best", "alternatives", "vs", "price", "howto", "persona",
         "persona2", "free")

# One template per kind per language. {cat} = the category in the buyer's
# words ("SEO tools for online stores"), {brand} = our brand, {comp} = a named
# competitor, {n} = a number.
TEMPLATES = {
    "ar": {
        "best": "أفضل {cat} في {country}",
        "alternatives": "إيه البدائل لـ{comp}؟",
        "vs": "{brand} ولا {comp}؟",
        "price": "إيه أرخص {cat}؟",
        "howto": "إزاي أختار {cat} المناسب لمتجري؟",
        "persona": "أفضل {cat} لمتجر صغير",
        "persona2": "أفضل {cat} لوكالة تسويق",
        "free": "{cat} مجانية فيه منها إيه؟",
    },
    "en": {
        "best": "best {cat} in {country}",
        "alternatives": "alternatives to {comp}",
        "vs": "{brand} vs {comp}",
        "price": "cheapest {cat}",
        "howto": "how do I choose the right {cat} for my store",
        "persona": "best {cat} for a small store",
        "persona2": "best {cat} for a marketing agency",
        "free": "what free {cat} are there",
    },
}

# Branded templates: measured for accuracy, never scored.
BRANDED = {
    "ar": ["هل {brand} كويس؟", "إيه مميزات {brand} وعيوبه؟", "كام سعر {brand}؟"],
    "en": ["is {brand} any good", "pros and cons of {brand}", "how much does {brand} cost"],
}


def _fill(template: str, **kw) -> str:
    return template.format(**kw).strip()


def build_questions(brand: str, category: str, competitors: list[str],
                    locale: str = "ar", country: str = "",
                    limit: int = 30) -> list[dict]:
    """Return the question set, branded ones included but flagged.

    Deterministic: the same inputs give the same ids, so a rerun compares like
    for like. `limit` caps the total (branded included) and never drops the
    first "best" question, which is the one a buyer opens with.
    """
    if locale not in TEMPLATES:
        raise ValueError(f"unsupported locale: {locale}")
    if not brand or not category:
        raise ValueError("brand and category are required")
    tpl = TEMPLATES[locale]
    comps = [c for c in (competitors or []) if c][:3]
    country = country or ("مصر" if locale == "ar" else "Egypt")

    rows: list[dict] = []

    def add(kind: str, text: str, branded: bool = False, competitor: str = "") -> None:
        rows.append({
            "id": f"{kind}-{len(rows) + 1}",
            "kind": kind,
            "text": text,
            "branded": branded,
            "competitor": competitor,
            "locale": locale,
        })

    add("best", _fill(tpl["best"], cat=category, country=country))
    for comp in comps:
        add("alternatives", _fill(tpl["alternatives"], comp=comp), competitor=comp)
    for comp in comps:
        add("vs", _fill(tpl["vs"], brand=brand, comp=comp), competitor=comp)
    add("price", _fill(tpl["price"], cat=category))
    add("howto", _fill(tpl["howto"], cat=category))
    add("persona", _fill(tpl["persona"], cat=category))
    add("persona2", _fill(tpl["persona2"], cat=category))
    add("free", _fill(tpl["free"], cat=category))
    # a second country/persona pass so the set reaches 20+ without repeating
    for comp in comps:
        add("best", _fill(tpl["best"], cat=f"{category} {comp}", country=country),
            competitor=comp)
    for comp in comps:
        add("persona2", _fill(tpl["persona2"], cat=f"{category} {comp}"),
            competitor=comp)
    for text in BRANDED[locale]:
        add("branded", _fill(text, brand=brand), branded=True)

    return rows[:max(1, limit)]


def scored_questions(rows: list[dict]) -> list[dict]:
    """The subset that counts toward the score: everything but branded."""
    return [r for r in rows if not r.get("branded")]

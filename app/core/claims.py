"""Verifiable claims, collected for a human to review (knowledge base R235).

The product is sold as a tool that checks a client's content. If it ever said
"this claim is false" and was wrong, the client would be attacked on their own
page because of us, so this module makes no judgement at all: it finds the
sentences that contain something a person could check (a statistic, a
superlative, a guarantee, a freshness promise) and returns them with their
page. A human decides what is true.

Pure: text in, claims out. No model, no network, no verdict.
"""
from __future__ import annotations

import re

# Order matters: a sentence is filed under the first type it matches, so the
# most checkable kind wins.
PATTERNS = [
    ("stat", re.compile(r"\d+(?:[.,]\d+)?\s*(?:%|\u066a)")),
    ("superlative", re.compile(
        r"(\u0627\u0644\u0623\u0648\u0644|\u0627\u0644\u0623\u0641\u0636\u0644|"
        r"\u0627\u0644\u0623\u0643\u0628\u0631|\u0627\u0644\u0623\u0633\u0631\u0639|"
        r"\u0627\u0644\u0623\u0631\u062e\u0635|\u0631\u0642\u0645 \u0648\u0627\u062d\u062f|"
        r"\bnumber one\b|\b#1\b|\bbest\b|\bleading\b|\btop-rated\b|\bthe first\b)", re.I)),
    ("guarantee", re.compile(
        r"(\u0645\u0636\u0645\u0648\u0646|100\s*%|"
        r"\u062e\u0627\u0644\u064a \u062a\u0645\u0627\u0645\u064b\u0627|"
        r"\u0628\u062f\u0648\u0646 \u0623\u064a|"
        r"\bguaranteed\b|\bno risk\b|\bzero risk\b|\bclinically proven\b)", re.I)),
    ("freshness", re.compile(
        r"(\u064a\u062a\u0645 \u0627\u0644\u062a\u062d\u062f\u064a\u062b|"
        r"\u0645\u062d\u062f\u062b \u064a\u0648\u0645\u064a\u064b\u0627|"
        r"\u0645\u062d\u062f\u0651\u062b \u064a\u0648\u0645\u064a\u064b\u0627|"
        r"\bupdated daily\b|\bupdated weekly\b|\bupdated monthly\b)", re.I)),
]

_SENTENCE_RE = re.compile(r"[^.!?\u061f\u3002\n]+[.!?\u061f]?")
MAX_PER_PAGE = 12
MAX_CHARS = 300


def claims(text: str) -> list[dict]:
    """Every sentence that carries something a person could verify."""
    found = []
    seen = set()
    for match in _SENTENCE_RE.finditer(text or ""):
        sentence = " ".join(match.group(0).split())
        if len(sentence) < 12:
            continue
        for kind, pattern in PATTERNS:
            if pattern.search(sentence):
                key = sentence[:120]
                if key in seen:
                    break
                seen.add(key)
                found.append({"type": kind, "text": sentence[:MAX_CHARS]})
                break
        if len(found) >= MAX_PER_PAGE:
            break
    return found


def summarise(pages) -> dict:
    """Group the claims of a crawl by page, ready for a human to review.

    `pages` is anything with .url and .extras. Pages with no claim signal are
    reported as unmeasured, never as clean.
    """
    out = []
    measured = 0
    unmeasured = 0
    for p in pages or []:
        sig = (p.extras or {}).get("claims")
        if not isinstance(sig, list):
            unmeasured += 1
            continue
        measured += 1
        for claim in sig:
            out.append({"url": getattr(p, "url", ""), "type": claim.get("type"),
                        "text": claim.get("text")})
    return {"claims": out, "pages_measured": measured,
            "pages_unmeasured": unmeasured,
            "note_ar": ("هذه قائمة للمراجعة البشرية: تجمع الأداة الجمل التي فيها ادعاء قابل للتحقق "
                        "ومش بتحكم إذا كان الادعاء صح أو غلط.")}

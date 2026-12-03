"""ب3 — HTML validity signals a reader actually sees.

Three checks, all driven by values the crawler records in `extras` (raw HTML
is never stored, so they are computed once at extraction time):

* broken_markup  — tag text leaked into the visible page ("</div>" on screen)
* empty_heading  — an H2/H3 that renders with no text at all
* text_truncated — the body text stops mid-word, so the page looks cut off

Pages crawled before these keys existed have no signal, and are skipped rather
than reported clean.
"""
import re

from ..base import register, Check

_TERMINAL = (".", "!", "?", ":", "\u061f", "\u06d4", "\u2026", "\u00bb", '"',
             "\u201d", ")", "]", "\u00ab", "\u201c")
_WORDISH = re.compile(r"[\w\u0600-\u06FF]")


def _tail_truncated(tail: str) -> bool:
    """True when the text stops on a word that never finished its sentence."""
    t = (tail or "").rstrip()
    if len(t) < 80:
        return False
    if t.endswith(_TERMINAL):
        return False
    # "…word" or "word-" is a hard cut, not a stylistic ending
    last = t.rsplit(None, 1)[-1] if t.split() else ""
    return bool(_WORDISH.search(last)) and len(last) >= 3


def run(ctx):
    out = []
    for p in ctx.ok_pages:
        ex = p.extras or {}
        url = p.url
        leaked = ex.get("leaked_tags")
        if leaked:
            out.append({"check_id": "broken_markup", "severity": "high",
                        "page_id": p.id,
                        "details": {"url": url, "count": leaked}})
        empty = ex.get("empty_headings")
        if empty:
            out.append({"check_id": "empty_heading", "severity": "medium",
                        "page_id": p.id,
                        "details": {"url": url, "count": empty}})
        tail = ex.get("text_tail")
        if tail is not None and (p.word_count or 0) >= 120 and _tail_truncated(tail):
            out.append({"check_id": "text_truncated", "severity": "low",
                        "page_id": p.id,
                        "details": {"url": url, "tail": tail[-80:]}})
    return out


register(Check(
    "broken_markup", "high",
    "وسوم HTML مكسورة", "Broken HTML markup",
    "فيه كود HTML ظاهر في نص الصفحة نفسه، يعني وسم مفتوح أو مقفول غلط.",
    "Raw HTML is showing up in the page text, meaning a tag is unclosed or mismatched.",
    "صلّح الوسم المكسور في القالب؛ النص الظاهر للمستخدم لازم يبقى نصًا نظيفًا.",
    "Fix the broken tag in the template so the visible text is clean.", run))
register(Check(
    "empty_heading", "medium",
    "عنوان H2/H3 فاضي", "Empty H2/H3 heading",
    "فيه عنوان فرعي من غير أي نص، بيسيب فراغ في بنية الصفحة.",
    "A subheading renders with no text, leaving a hole in the page structure.",
    "امسح العنوان الفاضي أو اكتب فيه نصًا يوصف القسم.",
    "Remove the empty heading or give it text that describes the section.", run))
register(Check(
    "text_truncated", "low",
    "نص مبتور", "Truncated text",
    "نص الصفحة بيقف في نص الكلمة، غالبًا المحتوى مقطوع أو مستورد ناقص.",
    "The page text stops mid-word, so the content looks cut off or partly imported.",
    "راجع نهاية المحتوى وكمّله؛ لو ده ملخص مقصود خلّي آخره علامة ترقيم واضحة.",
    "Check the end of the content and complete it; if the cut is intended, end it on clear punctuation.", run))

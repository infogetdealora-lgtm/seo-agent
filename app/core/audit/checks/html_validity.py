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
    "يظهر كود HTML في نص الصفحة نفسه، أي أن وسمًا مفتوحًا أو مغلقًا بشكل خاطئ.",
    "Raw HTML is showing up in the page text, meaning a tag is unclosed or mismatched.",
    "أصلح الوسم المكسور في القالب؛ يجب أن يكون النص الظاهر للمستخدم نصًا نظيفًا.",
    "Fix the broken tag in the template so the visible text is clean.", run))
register(Check(
    "empty_heading", "medium",
    "عنوان H2/H3 فارغ", "Empty H2/H3 heading",
    "يوجد عنوان فرعي بلا أي نص، مما يترك فراغًا في بنية الصفحة.",
    "A subheading renders with no text, leaving a hole in the page structure.",
    "احذف العنوان الفارغ أو اكتب فيه نصًا يصف القسم.",
    "Remove the empty heading or give it text that describes the section.", run))
register(Check(
    "text_truncated", "low",
    "نص مبتور", "Truncated text",
    "ينقطع نص الصفحة في منتصف كلمة، وغالبًا المحتوى مقطوع أو مستورد ناقصًا.",
    "The page text stops mid-word, so the content looks cut off or partly imported.",
    "راجع نهاية المحتوى وأكمله؛ وإن كان الاختصار مقصودًا فاجعل آخره علامة ترقيم واضحة.",
    "Check the end of the content and complete it; if the cut is intended, end it on clear punctuation.", run))

"""Citability (AEO/GEO) checks: is the content shaped so AI answers can
quote it? Based on the GEO paper heuristics + research report part 3:
direct answer up top, question-shaped headings, short self-contained
paragraphs, stats/sources/quotes, visible update dates.

All checks read page.extras (filled by the crawler's extractor); pages
crawled before this feature have extras=None and are skipped, never
false-flagged. Only content pages (word_count >= 300) are evaluated."""
from ..base import register, Check

MIN_WORDS = 300
ANSWER_MIN, ANSWER_MAX = 25, 80
LONG_PARA_WORDS = 60


def _content_pages(ctx):
    for p in ctx.ok_pages:
        if (p.word_count or 0) >= MIN_WORDS and p.extras:
            yield p


def run(ctx):
    out = []
    for p in _content_pages(ctx):
        ex = p.extras or {}
        url = p.url
        fpw = ex.get("first_paragraph_words", 0)
        if fpw < ANSWER_MIN or fpw > ANSWER_MAX:
            out.append({"check_id": "cit_no_direct_answer", "severity": "medium",
                        "page_id": p.id, "details": {"url": url,
                        "first_paragraph_words": fpw,
                        "snippet": (ex.get("first_paragraph") or "")[:160]}})
        if len(ex.get("headings") or []) >= 2 and not ex.get("question_headings"):
            out.append({"check_id": "cit_no_question_headings", "severity": "low",
                        "page_id": p.id, "details": {"url": url,
                        "headings": len(ex.get("headings") or [])}})
        if (ex.get("long_paras") or 0) >= 3:
            out.append({"check_id": "cit_long_paragraphs", "severity": "low",
                        "page_id": p.id, "details": {"url": url,
                        "long_paras": ex.get("long_paras"),
                        "limit": LONG_PARA_WORDS}})
        if not (ex.get("has_stats") or ex.get("has_blockquote") or ex.get("has_year")):
            out.append({"check_id": "cit_no_evidence", "severity": "medium",
                        "page_id": p.id, "details": {"url": url}})
        if not ex.get("has_update_date"):
            out.append({"check_id": "cit_no_update_date", "severity": "low",
                        "page_id": p.id, "details": {"url": url}})
    return out


register(Check("cit_no_direct_answer", "medium",
               "لا توجد إجابة مباشرة في أول فقرة", "No direct answer in the first paragraph",
               "محركات الإجابة بالذكاء الاصطناعي بتفضّل صفحة تبدأ بإجابة واضحة مكتفية بذاتها (٢٥-٨٠ كلمة تقريبًا).",
               "AI answer engines prefer pages that open with a clear self-contained answer (~25-80 words).",
               "افتح الصفحة بفقرة واحدة قصيرة تجاوب على سؤال القارئ مباشرة، وبعدها اشرح بالتفصيل.",
               "Open the page with one short paragraph that answers the reader's question directly, then go deeper.",
               run))
register(Check("cit_no_question_headings", "low",
               "العناوين ليست على شكل أسئلة", "Headings are not question-shaped",
               "العناوين الفرعية على شكل سؤال (كيف؟ لماذا؟ ما؟) تطابق طريقة الناس في سؤال مساعدات الذكاء الاصطناعي.",
               "Question-shaped subheadings match how people ask AI assistants.",
               "حوّل بعض العناوين الفرعية إلى أسئلة حقيقية يسألها جمهورك.",
               "Turn some subheadings into real questions your audience asks.",
               run))
register(Check("cit_long_paragraphs", "low",
               "فقرات طويلة صعبة الاقتباس", "Long paragraphs are hard to quote",
               "الفقرات الطويلة (أكثر من ٦٠ كلمة) يصعب اقتطافها كاقتباس مكتفٍ بذاته في إجابة.",
               "Paragraphs over 60 words are hard to lift as a self-contained quote.",
               "قسّم الفقرات الطويلة؛ اجعل كل فقرة فكرة واحدة مكتفية بذاتها.",
               "Split long paragraphs; keep each to one self-contained idea.",
               run))
register(Check("cit_no_evidence", "medium",
               "لا توجد إحصاءات أو اقتباسات أو تواريخ", "No stats, quotes or dates",
               "الإحصاءات والمصادر والاقتباسات والتواريخ تزيد فرص اختيار الصفحة كمصدر للاستشهاد.",
               "Stats, sources, quotes and dates raise the chance of being picked as a cited source.",
               "أضف رقمًا موثّقًا أو اقتباسًا مع مصدره أو تاريخًا واضحًا يدعم الكلام.",
               "Add a sourced stat, an attributed quote, or a clear date to back the claims.",
               run))
register(Check("cit_no_update_date", "low",
               "لا يوجد تاريخ تحديث ظاهر", "No visible update date",
               "تاريخ التحديث (ميتا article:modified_time أو وسم time) يطمئن محركات الإجابة إلى أن المحتوى حديث.",
               "An update date (article:modified_time meta or a time tag) reassures answer engines the content is fresh.",
               "أضف تاريخ «آخر تحديث» ظاهر أو وسم time بخاصية datetime.",
               "Add a visible 'last updated' date or a time tag with a datetime attribute.",
               run))

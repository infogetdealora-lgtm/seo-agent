"""The comparison reads what the visitor reads, not just <main>.

Page 19277 on couponatkom (2026-12-13): JSON-LD datePublished 2026-11-25 and the
page prints «25 نوفمبر 2026» in the article header, above <main>. The comparison
was fed the content scope (main/article) that near-duplicate detection needs, so
the date was invisible to it and the page was reported «مخالف».
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.core.crawler.extract import extract_page  # noqa: E402

BASE = "https://shop.example"

HTML = """<html lang="ar"><head><title>عروض فوغا كلوسيت</title>
<script type="application/ld+json">{"@context":"https://schema.org",
"@type":"Article","headline":"عروض فوغا كلوسيت",
"datePublished":"2026-11-25T15:29:19+00:00"}</script>
</head><body>
<header><div class="byline">تمت التجربة بتاريخ 25 نوفمبر 2026 داخل المتجر</div></header>
<main><h1>عروض فوغا كلوسيت</h1>
<p>جمعنا أكواد الخصم المتاحة وتجربتها واحدة واحدة، والنتيجة أن الكود الأول يعمل
على كل الفئات والكود الثاني على المنتجات المخفضة فقط، مع شحن مجاني فوق حد معين.</p>
<p>راجع شروط كل كود قبل استخدامه في صفحة الدفع، لأن بعض المتاجر تستثني فئات.</p>
</main></body></html>"""


def test_a_date_in_the_header_is_seen_by_the_comparison():
    data = extract_page(HTML, BASE + "/offers", BASE)
    sig = data["extras"]["schema_text"]
    assert [c["field"] for c in sig["unmatched"]] == [], sig
    # seen, not merely "cannot tell": the date is on the page, in the byline
    assert sig["unknown"] is None, sig


def test_the_duplicate_signals_still_use_the_content_scope():
    """word_count must stay on <main>: the header is shared chrome."""
    data = extract_page(HTML, BASE + "/offers", BASE)
    # main text is ~40 words; the byline above <main> adds 8 more
    assert data["word_count"] < 60, data["word_count"]

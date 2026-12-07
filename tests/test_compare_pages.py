from app.core.compare.pages import analyze, gaps, schema_types

OURS = """<html lang="ar"><head><title>كود خصم نمشي</title>
<meta name="description" content="خصومات نمشي"></head>
<body><h1>كود خصم نمشي</h1><h2>أكواد</h2><h2>أسئلة</h2>
<p>كود خصم نمشي يعمل على كل الطلبات. كود خصم نمشي متجدد.</p>
<script type="application/ld+json">{"@type":"FAQPage","mainEntity":[]}</script>
</body></html>"""

RIVAL = """<html lang="ar"><head><title>كود خصم نمشي 2026 - أفضل الخصومات</title>
<meta name="description" content="كل أكواد خصم نمشي المحدثة اليوم مع شرح الاستخدام"></head>
<body><h1>كود خصم نمشي</h1><h2>أكواد</h2><h2>أسئلة</h2><h2>طريقة الاستخدام</h2>
<p>كود خصم نمشي كود خصم نمشي كود خصم نمشي مع تفاصيل أطول عن الاستخدام والشروط.</p>
<script type="application/ld+json">{"@type":["FAQPage","Product"]}</script>
</body></html>"""


def test_analyze_reads_the_page():
    got = analyze(OURS, "https://x.test/p", "كود خصم نمشي")
    assert got["title"] == "كود خصم نمشي"
    assert got["h1_count"] == 1
    assert got["h2_count"] == 2
    assert got["keyword_hits"] == 3
    assert got["schema_types"] == ["FAQPage"]
    assert got["word_count"] > 0


def test_gaps_point_at_what_we_are_short_of():
    mine = analyze(OURS, "https://x.test/p", "كود خصم نمشي")
    rival = analyze(RIVAL, "https://y.test/p", "كود خصم نمشي")
    rows = gaps(mine, rival)
    by = {r["field"]: r for r in rows}
    assert by["keyword_hits"]["short"] == 1
    assert by["h2_count"]["short"] == 1
    assert by["schema_types"]["short"] == 1
    assert by["title_len"]["short"] > 0
    assert rows[0]["short"] >= rows[-1]["short"]


def test_gaps_are_zero_when_we_are_ahead():
    mine = analyze(RIVAL, "https://x.test/p", "كود خصم نمشي")
    rival = analyze(OURS, "https://y.test/p", "كود خصم نمشي")
    assert all(r["short"] == 0 for r in gaps(mine, rival))


def test_schema_types_flattens_nested_and_lists():
    assert schema_types({"@graph": [{"@type": "WebPage"}, {"@type": ["A", "B"]}]}) == ["A", "B", "WebPage"]
    assert schema_types(None) == []

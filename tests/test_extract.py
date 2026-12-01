from app.core.crawler.extract import extract_page

HTML = """<!doctype html><html lang="ar"><head>
<title>كود خصم نون 2026</title>
<meta name="description" content="أحدث أكواد خصم نون فعالة ومجرّبة">
<meta name="robots" content="index,follow">
<link rel="canonical" href="https://example.com/noon">
<link rel="alternate" hreflang="ar" href="https://example.com/noon">
<link rel="alternate" hreflang="en" href="https://example.com/en/noon">
<script type="application/ld+json">{"@context":"https://schema.org","@type":"Organization"}</script>
<script type="application/ld+json">{invalid json</script>
</head><body><h1>أكواد خصم نون</h1>
<img src="https://example.com/a.png"><img src="https://example.com/b.png" alt="كوبون">
<a href="/about">عننا</a><a href="https://other.com/x">خارجي</a>
<p>محتوى الصفحة هنا</p></body></html>"""


def test_extract_fields():
    d = extract_page(HTML, "https://example.com/noon", "https://example.com")
    assert d["title"] == "كود خصم نون 2026"
    assert d["meta_description"].startswith("أحدث")
    assert d["h1"] == "أكواد خصم نون"
    assert d["h1_count"] == 1
    assert d["canonical"] == "https://example.com/noon"
    assert d["lang"] == "ar"
    assert d["images_without_alt"] == 1
    assert d["schema_valid"] is False  # one invalid block
    assert len(d["hreflangs"]) == 2
    assert "https://example.com/about" in d["internal_links"]
    assert "https://other.com/x" not in d["internal_links"]


def test_mixed_content_flag():
    html = '<html><body><img src="http://insecure.com/x.png"></body></html>'
    d = extract_page(html, "https://example.com/", "https://example.com")
    assert d["mixed_content"] is True

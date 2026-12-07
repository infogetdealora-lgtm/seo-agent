from app.core.optimize.gaps import page_gaps

GOOD = dict(title="كود خصم نمشي 2026 لكل الطلبات والشحن المجاني", meta="خ" * 130, h1_count=1,
            word_count=900, images_without_alt=0, schema_json={"@type": "FAQPage"})


def test_a_clean_page_has_no_gaps():
    assert page_gaps(**GOOD) == []


def test_short_title_and_missing_meta_are_listed():
    rows = page_gaps(**{**GOOD, "title": "قصير", "meta": ""})
    keys = [r["key"] for r in rows]
    assert "title_short" in keys and "meta_missing" in keys
    assert rows[0]["gap"] >= rows[-1]["gap"]


def test_thin_content_and_images_and_schema():
    rows = page_gaps(**{**GOOD, "word_count": 100, "images_without_alt": 4, "schema_json": None})
    keys = [r["key"] for r in rows]
    assert "thin_content" in keys and "images_no_alt" in keys and "schema_missing" in keys
    assert {r["field"] for r in rows} <= {"title", "description", "content", "alt"}


def test_long_title_reports_the_overshoot():
    rows = page_gaps(**{**GOOD, "title": "ع" * 80})
    row = next(r for r in rows if r["key"] == "title_long")
    assert row["gap"] == 20


def test_h1_counts_both_ways():
    assert page_gaps(**{**GOOD, "h1_count": 0})[0]["key"] == "h1_missing"
    rows = page_gaps(**{**GOOD, "h1_count": 3})
    assert any(r["key"] == "h1_many" and r["gap"] == 2 for r in rows)


def test_schema_missing_reads_crawler_shape():
    from app.core.optimize.gaps import page_gaps
    base = dict(title="x" * 40, meta="y" * 130, h1_count=1, word_count=500,
                images_without_alt=0)
    empty = page_gaps(schema_json={"items": [], "valid": False}, **base)
    assert any(r["key"] == "schema_missing" for r in empty)
    filled = page_gaps(schema_json={"items": [{"@type": "FAQPage"}], "valid": True},
                       **base)
    assert not any(r["key"] == "schema_missing" for r in filled)

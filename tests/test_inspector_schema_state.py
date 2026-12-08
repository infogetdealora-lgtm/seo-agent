"""عيب 89: «سكيما صحيحة» must not be printed for a page that has none.

Measured live on 8d09259c: https://example.com (no JSON-LD at all) showed
«— · سكيما صحيحة» and schema_valid true, the same verdict as a page carrying
three real schema types. Three states now: none (null), valid (true), invalid
(false + the parser's reason).
"""
import json
from pathlib import Path

from app.core.crawler.extract import extract_page
from app.core.seo.inspect import inspect

ROOT = Path(__file__).resolve().parent.parent
TPL = (ROOT / "app" / "web" / "templates" / "inspector_zx.html").read_text(encoding="utf-8")


def test_the_three_states_come_out_of_the_extractor():
    none = extract_page("<html><body><p>لا شيء</p></body></html>",
                        "https://x.test/a", "https://x.test")
    valid = extract_page('<html><body><script type="application/ld+json">'
                         '{"@type":"Organization"}</script></body></html>',
                         "https://x.test/b", "https://x.test")
    broken = extract_page('<html><body><script type="application/ld+json">'
                          '{"@type": }</script></body></html>',
                          "https://x.test/c", "https://x.test")
    assert (none["schema_valid"], none["schema_error"]) == (None, "")
    assert (valid["schema_valid"], valid["schema_error"]) == (True, "")
    assert broken["schema_valid"] is False and broken["schema_error"]


def test_the_inspector_result_carries_the_reason_key():
    out = inspect("", "")
    assert out["schema_valid"] is None
    assert out["schema_error"] == ""


def test_the_screen_prints_all_three_states_and_the_reason():
    assert "result.schema_valid is none" in TPL
    assert "zx.insp.schema_none" in TPL
    assert "zx.insp.schema_invalid" in TPL
    assert "err=result.schema_error" in TPL


def test_both_catalogs_have_the_words():
    ar = json.loads((ROOT / "app" / "locales" / "ar.json").read_text(encoding="utf-8"))
    en = json.loads((ROOT / "app" / "locales" / "en.json").read_text(encoding="utf-8"))
    for key in ("zx.insp.schema_none", "zx.insp.schema_valid",
                "zx.insp.schema_invalid", "zx.insp.schema_invalid_generic"):
        assert key in ar and key in en, key
    assert ar["zx.insp.schema_none"] == "لا توجد سكيما"
    assert en["zx.insp.schema_none"] == "No schema found"
    assert en["zx.insp.schema_valid"] == "Schema valid"
    assert "{err}" in ar["zx.insp.schema_invalid"] and "{err}" in en["zx.insp.schema_invalid"]

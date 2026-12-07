"""N6: a change row whose target is an inline image shows words, not base64.

The stored id for those rows is "name:svg+xml;base64,…" — hundreds of
characters with no break opportunity. On a phone it widened /changes to 809px
(Fathi, 2026-12-07). The row keeps the id; the chip says «صورة مقترحة».
"""
from app.core.changes.display import chip_label, is_inline_image, short_entity

B64 = "name:svg+xml;base64," + "PHN2ZyB4bWxucz0iaHR0cDovL3d3dy53My5vcmcvMjAwMC9zdmci" * 6


def test_inline_image_ids_are_recognised():
    assert is_inline_image(B64)
    assert is_inline_image("data:image/gif;base64,R0lGODdh")
    assert not is_inline_image("https://shop.test/product/a")
    assert not is_inline_image("name:product-1")


def test_chip_says_suggested_image_in_both_languages():
    assert chip_label(B64, "image", "ar") == "صورة مقترحة"
    assert chip_label(B64, "image", "en") == "Suggested image"
    # no base64 reaches the screen through any path
    assert "base64" not in chip_label(B64, "image", "ar")
    assert "base64" not in short_entity(B64, "ar")


def test_ordinary_rows_keep_type_and_short_id():
    assert chip_label("https://shop.test/p/very-long-product-name-here-1234567890", "product", "ar").startswith("product #very-long")
    assert chip_label("name:product-1", "product", "en") == "product #product-1"


def test_a_stored_value_with_an_inline_image_shows_words():
    from app.core.changes.display import value_text
    raw = "data:image/svg+xml;base64," + "PHN2ZyB4bWxucz0i" * 20 + " — اتصل بنا | كوبوناتكم"
    out = value_text(raw, "ar")
    assert "base64" not in out
    assert "صورة مقترحة" in out
    assert "اتصل بنا | كوبوناتكم" in out
    assert value_text("نص عادي", "ar") == "نص عادي"

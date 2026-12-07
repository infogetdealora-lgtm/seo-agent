"""A change row's entity id is shown short, never as a raw data: URI."""


def test_inline_image_shows_a_label_not_base64():
    from app.core.changes.display import short_entity
    assert short_entity("data:image/svg+xml;base64,PHN2ZyB4bWxucz0i", "ar") == "صورة مقترحة"
    assert short_entity("data:image/gif;base64,R0lGODlhAQABAIAAAP", "en") == "Suggested image"


def test_file_name_and_url_show_the_file_not_the_path():
    from app.core.changes.display import short_entity
    assert short_entity("name:71-ctk-bn-and-gold.png") == "71-ctk-bn-and-gold.png"
    assert short_entity("https://couponatkom.com/wp-content/uploads/2026/11/67-ctk-cp4-hero-coupons-square2.webp") \
        == "67-ctk-cp4-hero-coupons-square2.webp"
    assert short_entity("") == ""
    long_name = "a" * 80
    assert len(short_entity(long_name)) == 42

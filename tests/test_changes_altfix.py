

def test_inline_data_image_gets_no_proposal():
    """A data: URI carries base64, not a file name: nothing honest to say, and
    nothing on the site to write it onto (live changes page, 2026-12-07)."""
    from app.core.changes import altfix
    assert altfix.alt_from_src("data:image/svg+xml;base64,PHN2ZyB4bWxucz0i") == ""
    assert altfix.suggest("data:image/svg+xml;base64,PHN2ZyB4bWxucz0i", "صفحة", "ar") == ""

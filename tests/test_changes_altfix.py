

def test_inline_data_image_gets_no_proposal():
    """A data: URI carries base64, not a file name: nothing honest to say, and
    nothing on the site to write it onto (live changes page, 2026-12-07)."""
    from app.core.changes.altfix import suggest_from_item
    assert suggest_from_item({"src": "data:image/svg+xml;base64,PHN2ZyB4bWxucz0i"}) \
        == ("", "none")

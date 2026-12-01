from app.core.audit.textwidth import pixel_width, TITLE_PX_LIMIT


def test_arabic_wider_than_latin():
    assert pixel_width("كوبون خصم") > pixel_width("coupon")


def test_limits_sane():
    assert pixel_width("a" * 60) <= TITLE_PX_LIMIT + 60
    assert pixel_width("") == 0

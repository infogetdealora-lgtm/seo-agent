from app.core.crawler.crawl import _clip


def test_clip_long_url_fits_varchar_1000():
    long = "https://accounts.google.com/v3/signin?" + "x" * 1500
    assert len(_clip(long)) == 1000


def test_clip_keeps_short_and_none():
    assert _clip("https://a.b/c") == "https://a.b/c"
    assert _clip(None) is None

"""Alt text comes from the page, and an unclear image keeps no alt.

The fixer used to read only the file name, so IMG_2231 got no suggestion and
yellow-running-shoes-800x600.jpg got a thin one. The page already says what an
image is: its caption, its title attribute, the link it sits in, the block of
text around it. Those come first now, and an image with none of them is left
alone instead of being described by guesswork (د. أحمد, 8 December).
"""
from selectolax.lexbor import LexborHTMLParser as HTMLParser

from app.core.changes.altfix import suggest_from_item


def test_the_caption_is_the_first_source():
    item = {"src": "https://x.test/a/IMG_2231.jpg",
            "caption": "حذاء جري أصفر على مضمار",
            "title": "shoe", "link": "shop", "near": "نص قريب"}
    text, source = suggest_from_item(item, "صفحة")
    assert source == "caption"
    assert text == "حذاء جري أصفر على مضمار"


def test_the_title_attribute_comes_next():
    text, source = suggest_from_item(
        {"src": "https://x.test/IMG_1.jpg", "title": "مضمار رياضي"}, "صفحة")
    assert (text, source) == ("مضمار رياضي", "title")


def test_link_text_is_used_when_there_is_no_caption_or_title():
    text, source = suggest_from_item(
        {"src": "https://x.test/IMG_2.jpg", "link": "صفحة الأحذية"}, "صفحة")
    assert (text, source) == ("صفحة الأحذية", "link")


def test_a_descriptive_file_name_still_helps():
    text, source = suggest_from_item(
        {"src": "https://x.test/yellow-running-shoes-800x600.jpg"}, "صفحة")
    assert source == "filename"
    assert "yellow" in text and "800" not in text


def test_nearby_page_text_is_the_last_resort():
    text, source = suggest_from_item(
        {"src": "https://x.test/9f8e7d6c5b4a39281706.jpg",
         "near": "هذا القسم يشرح كيفية اختيار الحذاء المناسب"}, "صفحة")
    assert source == "near"
    assert text.startswith("هذا القسم")


def test_an_image_with_nothing_around_it_keeps_no_alt():
    text, source = suggest_from_item(
        {"src": "https://x.test/9f8e7d6c5b4a39281706.jpg"}, "صفحة")
    assert (text, source) == ("", "none")


def test_the_crawler_records_the_page_context_around_an_image():
    from app.core.crawler.extract import _image_context

    html = """
    <html><body>
      <figure>
        <img src="/a.jpg">
        <figcaption>مدرج المطار ليلًا</figcaption>
      </figure>
      <a href="/shoes"><img src="/b.jpg"></a>
      <p><img src="/c.jpg" title="خريطة المتجر"> نص الفقرة عن المتجر</p>
    </body></html>
    """
    tree = HTMLParser(html)
    imgs = tree.css("img")
    a, b, c = (_image_context(i) for i in imgs)
    assert a.get("caption") == "مدرج المطار ليلًا"
    assert not b.get("link")  # an image alone inside a link has no link text
    assert c.get("title") == "خريطة المتجر"
    assert "المتجر" in (c.get("near") or "")


def test_a_measurement_pixel_is_never_given_an_alt():
    from app.core.changes.altfix import is_tracker

    assert is_tracker("https://www.facebook.com/tr?id=14392065379263&ev=PageView")
    assert is_tracker("https://www.google-analytics.com/collect?v=1")
    assert not is_tracker("https://shop.test/wp-content/uploads/shoes.jpg")

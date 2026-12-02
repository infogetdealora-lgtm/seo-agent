"""Visibility checks (OG/Twitter, viewport, lang/dir, schema type, sameAs/video)."""
from types import SimpleNamespace as NS
from app.core.audit.base import REGISTRY, Ctx
from app.core.audit import checks  # noqa: F401  (registers checks)
from app.core.crawler.extract import extract_page

FULL = {"og_title": True, "og_description": True, "og_image": True, "og_type": "website",
        "twitter_card": True, "viewport": True, "html_lang": "en", "html_dir": "ltr",
        "schema_types": [], "has_sameas": False, "has_video": False, "has_article_meta": False}


def pg(i, url, vis=None, robots="", extras=None):
    ex = dict(extras or {})
    if vis is not None:
        ex["vis"] = vis
    return NS(id=i, url=url, status_code=200, robots_meta=robots, extras=ex)


def run(cid, pages):
    c = Ctx(pages=pages, all_pages=pages, base_url="https://a.test", settings=None)
    return REGISTRY[cid].issues(c)


def test_registered():
    for cid in ("og_twitter_missing", "viewport_missing", "lang_dir_mismatch",
                "schema_type_missing", "sameas_missing", "video_schema_missing"):
        assert cid in REGISTRY


def test_clean_inner_page_has_no_issues():
    p = pg(1, "https://a.test/en/page", FULL)
    for cid in ("og_twitter_missing", "viewport_missing", "lang_dir_mismatch",
                "schema_type_missing", "video_schema_missing"):
        assert run(cid, [p]) == []


def test_old_pages_without_vis_and_noindex_skipped():
    old = pg(1, "https://a.test/x", None)
    nx = pg(2, "https://a.test/y", dict(FULL, viewport=False), robots="noindex,nofollow")
    assert run("viewport_missing", [old, nx]) == []


def test_og_twitter_lists_missing_tags():
    i = run("og_twitter_missing", [pg(1, "https://a.test/p", dict(FULL, og_image=False, twitter_card=False))])
    assert len(i) == 1 and i[0]["details"]["missing"] == ["og_image", "twitter_card"]


def test_viewport():
    assert len(run("viewport_missing", [pg(1, "https://a.test/p", dict(FULL, viewport=False))])) == 1


def test_lang_dir_cases():
    cases = [(dict(html_lang=""), "lang_missing"),
             (dict(html_lang="ar", html_dir=""), "arabic_without_rtl"),
             (dict(html_lang="en", html_dir="rtl"), "rtl_on_ltr_language")]
    for over, want in cases:
        i = run("lang_dir_mismatch", [pg(1, "https://a.test/p", dict(FULL, **over))])
        assert i and i[0]["details"]["problem"] == want, want
    i = run("lang_dir_mismatch", [pg(1, "https://a.test/ar/p", dict(FULL, html_lang="en"))])
    assert i[0]["details"]["problem"] == "lang_differs_from_url_section"
    assert run("lang_dir_mismatch", [pg(1, "https://a.test/ar/p", dict(FULL, html_lang="ar-EG", html_dir="rtl"))]) == []


def test_schema_type_expected():
    art = pg(1, "https://a.test/p", dict(FULL, og_type="article"))
    assert run("schema_type_missing", [art])[0]["details"]["expected"] == ["Article"]
    ok = pg(2, "https://a.test/p2", dict(FULL, og_type="article", schema_types=["BlogPosting"]))
    assert run("schema_type_missing", [ok]) == []
    faq = pg(3, "https://a.test/p3", FULL, extras={"faq_pairs": [{"q": "a?", "a": "b"}, {"q": "c?", "a": "d"}]})
    assert run("schema_type_missing", [faq])[0]["details"]["expected"] == ["FAQPage"]
    prod = pg(4, "https://a.test/p4", dict(FULL, og_type="product"))
    assert run("schema_type_missing", [prod])[0]["details"]["expected"] == ["Product"]


def test_sameas_home_only_and_video():
    home = pg(1, "https://a.test/en/", dict(FULL, schema_types=["Organization"], has_sameas=False))
    inner = pg(2, "https://a.test/en/page", FULL)
    assert [i["details"]["url"] for i in run("sameas_missing", [home, inner])] == ["https://a.test/en/"]
    good = pg(3, "https://a.test/", dict(FULL, schema_types=["Organization"], has_sameas=True))
    assert run("sameas_missing", [good]) == []
    vid = pg(4, "https://a.test/v", dict(FULL, has_video=True))
    assert len(run("video_schema_missing", [vid])) == 1
    assert run("video_schema_missing", [pg(5, "https://a.test/v2", dict(FULL, has_video=True, schema_types=["VideoObject"]))]) == []


def test_extract_page_vis_signals():
    html = """<html lang="ar" dir="rtl"><head><meta name="viewport" content="width=device-width">
    <meta property="og:title" content="t"><meta property="og:image" content="i">
    <meta name="twitter:card" content="summary">
    <script type="application/ld+json">{"@graph":[{"@type":"Organization","sameAs":["https://x.com/a"]},{"@type":["Article"]}]}</script>
    </head><body><iframe src="https://www.youtube.com/embed/abc"></iframe><p>hello world text here</p></body></html>"""
    v = extract_page(html, "https://a.test/", "https://a.test")["extras"]["vis"]
    assert v["viewport"] and v["og_title"] and v["og_image"] and not v["og_description"]
    assert v["twitter_card"] and v["html_lang"] == "ar" and v["html_dir"] == "rtl"
    assert set(v["schema_types"]) == {"Organization", "Article"} and v["has_sameas"]
    assert v["has_video"]

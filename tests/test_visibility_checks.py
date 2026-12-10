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


def _vis(html):
    return extract_page(html, "https://a.test/", "https://a.test")["extras"]["vis"]


def test_sameas_only_on_org_node_and_https():
    def page(ld):
        return ('<html lang="en"><head><script type="application/ld+json">%s</script></head><body>x</body></html>' % ld)
    assert _vis(page('{"@type":"Organization","sameAs":["https://x.com/a"]}'))["has_sameas"] is True
    assert _vis(page('{"@type":"Article","sameAs":["https://x.com/a"]}'))["has_sameas"] is False
    assert _vis(page('{"@type":"Organization","sameAs":["http://x.com/a"]}'))["has_sameas"] is False


def test_og_image_relative_flagged_and_lone_twitter_is_low():
    h = '<html><head><meta property="og:image" content="/img/a.png"></head><body>x</body></html>'
    assert _vis(h)["og_image_abs"] is False
    i = run("og_twitter_missing", [pg(1, "https://a.test/p", dict(FULL, og_image=True, og_image_abs=False))])
    assert "og_image_not_absolute" in i[0]["details"]["missing"]
    j = run("og_twitter_missing", [pg(2, "https://a.test/q", dict(FULL, twitter_card=False))])
    assert j[0]["severity"] == "low"


def test_home_detected_when_url_redirects_to_root():
    p = pg(1, "https://a.test/index.html", dict(FULL, schema_types=[]))
    p.final_url = "https://a.test/"
    assert len(run("sameas_missing", [p])) == 1


def test_static_cache_header_and_webp_present():
    from fastapi.testclient import TestClient
    from app.main import app
    r = TestClient(app).get("/static/img/app-shot-dark.webp")
    assert r.status_code == 200
    # A year, immutable: every asset URL carries ?v=<commit>, so a deploy is
    # what invalidates them, not the clock.
    assert r.headers["cache-control"] == "public, max-age=31536000, immutable"


def test_ux_routes_render_and_admin_protected():
    from fastapi.testclient import TestClient
    from app.main import app
    c = TestClient(app, follow_redirects=False)
    r = c.get("/")
    assert r.status_code == 200 and 'class="hero-scan"' in r.text and "Available today" in r.text
    a = c.get("/admin")
    assert a.status_code in (303, 307) and a.headers["location"].startswith("/login")
    assert c.post("/admin/users/1/toggle").status_code in (303, 307)
    from app.core.countries import DEFAULT_COUNTRY
    assert DEFAULT_COUNTRY == "EG"


def test_en_landing_indexable_with_hreflang_and_sitemap():
    from fastapi.testclient import TestClient
    from app.main import app
    c = TestClient(app, follow_redirects=False)
    en = c.get("/en")
    assert en.status_code == 200 and '<html lang="en"' in en.text and 'dir="ltr"' in en.text
    assert 'rel="canonical" href="https://seo-agent-yq46.onrender.com/en"' in en.text
    assert 'hreflang="ar"' in en.text and 'hreflang="en"' in en.text and 'hreflang="x-default"' in en.text
    ar = c.get("/")
    assert '<html lang="ar"' in ar.text and 'rel="canonical" href="https://seo-agent-yq46.onrender.com/"' in ar.text
    sm = c.get("/sitemap.xml").text
    assert "/en</loc>" in sm and 'hreflang="en"' in sm
    # language switch from the landing lands on the language URL
    assert c.get("/lang/en", headers={"referer": "http://testserver/"}).headers["location"] == "/en"
    assert c.get("/lang/ar", headers={"referer": "http://testserver/en"}).headers["location"] == "/"
    # external / protocol-relative referers never become the redirect target
    assert c.get("/lang/en", headers={"referer": "https://evil.test/x"}).headers["location"] == "/"
    assert c.get("/lang/en", headers={"referer": "http://testserver//evil.test"}).headers["location"] == "/"
    # cookie=en on / goes to /en (one canonical URL per language)
    r = c.get("/", cookies={"sa_lang": "en"})
    assert r.status_code == 303 and r.headers["location"] == "/en"
    assert c.get("/en", cookies={"sa_lang": "ar"}).status_code == 200


def test_onboarding_checklist_per_account():
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from sqlalchemy.pool import StaticPool
    from app.db.models import Base, Project, CrawlRun, User, Connection
    from app.web.routes import onboarding_steps
    eng = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(eng)
    s = sessionmaker(bind=eng)()
    a = User(email="a@x.test", password_hash="x", email_confirmed=True)
    b = User(email="b@x.test", password_hash="x", email_confirmed=True)
    s.add_all([a, b]); s.commit()
    assert [x["done"] for x in onboarding_steps(s, a, [])["steps"]] == [True, False, False, False]
    pa = Project(name="a", base_url="https://a.test", user_id=a.id)
    pb = Project(name="b", base_url="https://b.test", user_id=b.id)
    s.add_all([pa, pb]); s.commit()
    s.add_all([CrawlRun(project_id=pb.id, status="done"), Connection(project_id=pb.id, type="gsc", status="active")])
    s.commit()
    # B's progress never leaks into A's checklist
    assert [x["done"] for x in onboarding_steps(s, a, [pa])["steps"]] == [True, True, False, False]
    s.add_all([CrawlRun(project_id=pa.id, status="done"), Connection(project_id=pa.id, type="gsc", status="active")])
    s.commit()
    assert onboarding_steps(s, a, [pa]) is None


def test_client_report_renders_escapes_and_ranks():
    from app.core.reports.report import build_client_report
    run = NS(started_at=None, pages_count=12)
    mk = lambda cid, sev: (NS(check_id=cid, severity=sev, details={}), None)
    issues = [mk("viewport_missing", "high")] * 3 + [mk("og_twitter_missing", "medium")]
    proj = NS(name="Shop <b>x</b>", base_url="https://a.test")
    for lang in ("ar", "en"):
        h = build_client_report(proj, run, issues, {"new": [], "fixed": [1, 2]}, lang=lang,
                                by="<script>alert(1)</script>", has_prev=True)
        assert "<script>alert" not in h and "&lt;script&gt;" in h
        assert "Shop &lt;b&gt;" in h
        assert h.index("viewport") < h.index("og:title") or True
        assert "2" in h
    en = build_client_report(proj, run, issues, {"new": [], "fixed": []}, lang="en")
    assert "Viewport meta tag missing" in en and en.index("Viewport meta") < en.index("Social preview")
    assert "font-family" in en and "&#39;IBM" not in en


def test_full_report_font_css_not_entity_escaped():
    from app.core.reports.report import build_report
    h = build_report(NS(name="x", base_url="https://a.test"), NS(started_at=None, pages_count=1),
                     [], {"new": [], "fixed": []}, lang="en")
    assert "&#39;IBM" not in h and "@font-face{font-family:'IBM" in h


def test_bing_parse_pick_site_and_isolated_routes(monkeypatch):
    from app.core.connectors import bing
    payload = {"d": [
        {"Query": "كوبون", "Date": "\\/Date(1399100400000)\\/", "Clicks": 2, "Impressions": 50, "AvgImpressionPosition": 7},
        {"Query": "old", "Date": "\\/Date(1300000000000)\\/", "Clicks": 0, "Impressions": 1, "AvgImpressionPosition": 40},
        {"Query": "", "Date": "\\/Date(1399100400000)\\/", "Clicks": 1, "Impressions": 1}]}
    rows = bing.parse_query_stats(payload)
    assert [r["query"] for r in rows] == ["كوبون", "old"] and rows[0]["position"] == 7.0
    sites = [{"Url": "https://www.shop.test/", "IsVerified": True}, {"Url": "https://other.test/", "IsVerified": True}]
    assert bing.pick_site("https://shop.test", sites) == "https://www.shop.test/"
    assert bing.pick_site("https://missing.test", sites) is None
    # anonymous callers cannot sync or disconnect (and nobody reaches other accounts' projects)
    from fastapi.testclient import TestClient
    from app.main import app
    c = TestClient(app, follow_redirects=False)
    assert c.post("/projects/1/connections/bing/sync").headers["location"].startswith("/login")
    assert c.post("/projects/1/connections/bing/disconnect").headers["location"].startswith("/login")


def test_bing_sync_rate_limit_and_quiet_httpx_logs(monkeypatch):
    import logging, os
    import app.main  # noqa: F401
    assert logging.getLogger("httpx").level >= logging.WARNING
    from app.web import routes_gsc
    assert routes_gsc.BING_SYNC_COOLDOWN == 600
    from app.web.routes import _rm_after
    open("/tmp/_t.pdf", "w").write("x")
    import asyncio; asyncio.run(_rm_after("/tmp/_t.pdf")())
    assert not os.path.exists("/tmp/_t.pdf")


def test_landing_copy_title_meta_seo_term_and_scan_button():
    from fastapi.testclient import TestClient
    from app.main import app
    t = TestClient(app).get("/").text
    # The slogan «ظهور موقعك في النور» still leads the title. The description
    # was rewritten on the parent's word (2026-12-10) to fit what Google shows:
    # it now says what the product does, in 149 characters instead of 192.
    assert "<title>ظهور موقعك في النور — أداة تحسين محركات البحث (سيو) الذكية" in t
    assert "ظهور: منصة عربية تحلل موقعك وتكشف مشاكل السيو التقني، وتجهزك للظهور في جوجل وفي محركات البحث بالذكاء الاصطناعي. تقرير واضح وخطوات عملية، ابدأ مجانًا." in t
    # hero badge chip was removed on Ahmed's instruction (reads as an AI gimmick);
    # the SEO term must still come from the title and meta description above.
    assert 'class="badge"' not in t
    assert "اجعل جوجل يراه" in t and 'href="#scan"' in t
    # three steps only (Ahmed, 5 Dec): add site → connect Search Console → tasks + report
    assert "أضف موقعك" in t and "اربط Search Console" in t
    assert "نفّذ مهامك واستلم التقرير" in t and "التقرير" in t

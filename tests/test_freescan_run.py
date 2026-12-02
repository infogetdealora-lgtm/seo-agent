"""Regression: the free scan must complete end to end (it crashed on live when
citability checks read page.extras and the scan's page objects had none)."""
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.db.models import Base, FreeScan
from app.core import freescan

HTML = ("<html lang='en'><head><title>Hello world page title here</title>"
        "<meta name='description' content='A short description.'></head>"
        "<body><h1>Hello</h1><p>" + "word " * 120 + "</p>"
        "<img src='a.png'></body></html>")


def test_run_scan_completes(monkeypatch):
    def fake_fetch(client, url, timeout=2.0, **kw):
        if url.endswith("robots.txt"):
            return {"status": 404, "html": "", "final_url": url, "load_ms": 1, "redirect_chain": []}
        return {"status": 200, "html": HTML, "final_url": url, "load_ms": 5, "redirect_chain": []}
    monkeypatch.setattr(freescan, "fetch", fake_fetch)
    monkeypatch.setattr(freescan, "detect_platform", lambda *a, **k: "custom")
    eng = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(eng)
    db = sessionmaker(bind=eng)()
    sc = freescan.start_scan(db, "https://example.com/", "1.1.1.1")
    freescan.run_scan(db, sc.id)
    sc = db.get(FreeScan, sc.id)
    assert sc.status == "done", sc.error
    assert sc.score is not None and sc.pages_count >= 1


def test_root_with_and_without_slash_is_one_page(monkeypatch):
    html = HTML.replace("<body>", "<body><a href='/'>home</a><a href='https://example.com'>h2</a>")
    def fake_fetch(client, url, timeout=2.0, **kw):
        if url.endswith("robots.txt"):
            return {"status": 404, "html": "", "final_url": url, "load_ms": 1, "redirect_chain": []}
        return {"status": 200, "html": html, "final_url": url, "load_ms": 5, "redirect_chain": []}
    monkeypatch.setattr(freescan, "fetch", fake_fetch)
    monkeypatch.setattr(freescan, "detect_platform", lambda *a, **k: "custom")
    eng = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(eng)
    db = sessionmaker(bind=eng)()
    sc = freescan.start_scan(db, "https://example.com", "1.1.1.1")
    freescan.run_scan(db, sc.id)
    sc = db.get(FreeScan, sc.id)
    assert sc.status == "done" and sc.pages_count == 1
    assert not [i for i in sc.issues if i["check_id"] in ("duplicate_content", "title_duplicate")]


def test_detect_woocommerce_needs_markup_not_plain_text():
    from app.core.crawler.detect import detect_platform
    import httpx
    class C(httpx.Client):
        def get(self, *a, **k):
            return httpx.Response(404, request=httpx.Request("GET", a[0]))
    c = C()
    assert detect_platform("https://x.test", client=c, homepage_html="<p>We support WordPress and WooCommerce</p>") == "generic"
    assert detect_platform("https://x.test", client=c, homepage_html='<link href="/wp-content/plugins/woocommerce/a.css">') == "woocommerce"


WOO_HTML = """<!doctype html><html><head>
<link rel='stylesheet' id='woocommerce-general-css' href='https://shop.example/wp-content/plugins/woocommerce/assets/css/woocommerce.css?ver=8.9' />
<script>var woocommerce_params={"ajax_url":"/wp-admin/admin-ajax.php"};</script></head>
<body class="home page-template woocommerce woocommerce-page"><div class="wc-block-grid"></div></body></html>"""


def test_detect_real_woocommerce_html_and_zuhoor_landing():
    import httpx
    from fastapi.testclient import TestClient
    from app.main import app
    from app.core.crawler.detect import detect_platform

    class C(httpx.Client):
        def get(self, *a, **k):
            return httpx.Response(404, request=httpx.Request("GET", a[0]))
    c = C()
    assert detect_platform("https://shop.example", client=c, homepage_html=WOO_HTML) == "woocommerce"
    for path in ("/landing", "/en"):
        html = TestClient(app).get(path).text
        assert "WooCommerce" in html  # the word is on the page (supported-platforms list)
        assert detect_platform("https://zuhoor.example", client=c, homepage_html=html) == "generic"

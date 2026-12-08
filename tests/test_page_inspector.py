"""The page inspector measures a URL and says so when it cannot (ج-16).

The screen and the JSON API read the same function. What is tested here is
that every figure comes from the fetched HTML, and that a page which could not
be read returns a reason with no numbers rather than a screen full of zeros.
"""
import os

os.environ.setdefault("DATABASE_URL", "sqlite:////tmp/inspector.db")
os.environ.setdefault("ENCRYPTION_KEY", "3rZ8kM0aWQ2yTn5vBc1xLp7dHs4jFg6uKe9oRi2tYq8=")
from fastapi.testclient import TestClient  # noqa: E402

from app.main import app  # noqa: E402
from app.web import auth  # noqa: E402

client = TestClient(app)

HTML = """<!doctype html><html lang="ar"><head>
<title>كود خصم نمشي</title>
<meta name="description" content="كوبونات نمشي اليوم">
<link rel="canonical" href="https://couponatkom.com/namshi/">
<script type="application/ld+json">{"@context":"https://schema.org","@type":"Offer"}</script>
</head><body>
<h1>كود خصم نمشي</h1><h2>كوبونات</h2><h2>عروض</h2>
<p>كود خصم نمشي كود خصم نمشي يعمل اليوم على كل المتجر.</p>
<a href="/about">عننا</a> <a href="https://namshi.com/x">نمشي</a>
<img src="/a.png" alt="صورة"> <img src="/b.png">
</body></html>"""

OK = {"final_url": "https://couponatkom.com/namshi/", "status": 200,
      "html": HTML, "load_ms": 123, "redirect_chain": [], "error": None}


def _setup(email):
    from app.db.models import Project
    from app.db.session import SessionLocal
    db = SessionLocal()
    u = db.query(auth.User).filter_by(email=email).first()
    if not u:
        u = auth.create_user(db, email, "Passw0rd-insp", confirmed=True)
    p = Project(user_id=u.id, name="insp", base_url="https://couponatkom.com",
                default_language="ar", country="EG")
    db.add(p)
    db.commit()
    db.refresh(p)
    pid = p.id
    db.close()
    client.post("/login", data={"email": email, "password": "Passw0rd-insp"})
    return pid


def test_every_fact_comes_from_the_page(monkeypatch):
    from app.core.seo import inspect as mod
    monkeypatch.setattr(mod, "fetch", lambda *a, **k: OK)
    out = mod.inspect("https://couponatkom.com/namshi/", "كود خصم نمشي")
    assert out["error"] == ""
    assert out["status"] == 200 and out["load_ms"] == 123
    assert out["bytes"] == len(HTML.encode())
    assert out["title"] == "كود خصم نمشي" and out["title_len"] == len("كود خصم نمشي") == 12
    assert out["meta_len"] == len("كوبونات نمشي اليوم")
    assert out["h1_count"] == 1
    assert out["headings"].get("h2") == 2
    assert out["canonical"] == "https://couponatkom.com/namshi/"
    assert "Offer" in out["schema_types"]
    assert out["links_internal"] >= 1 and out["links_external"] >= 1
    assert out["images"] == 2 and out["images_missing_alt"] == 1
    assert out["word_count"] > 0
    assert out["keyword_hits"] >= 2  # measured on the article text
    assert out["keyword_density"] > 0


def test_the_density_is_measured_on_the_article_not_the_menus(monkeypatch):
    """ج-17: trafilatura strips the chrome before the words are counted."""
    from app.core.seo import inspect as mod
    monkeypatch.setattr(mod, "fetch", lambda *a, **k: OK)
    out = mod.inspect("https://couponatkom.com/namshi/", "كود خصم نمشي")
    assert out["text_source"] == "trafilatura"
    assert out["main_words"] and out["main_words"] <= out["word_count"]
    assert out["keyword_hits"] >= 2
    assert out["keyword_density"] > 0


def test_without_the_library_the_page_text_is_used_and_named(monkeypatch):
    from app.core.seo import inspect as mod
    monkeypatch.setattr(mod, "fetch", lambda *a, **k: OK)
    monkeypatch.setattr(mod, "_main_text", lambda html, url: ("", ""))
    out = mod.inspect("https://couponatkom.com/namshi/", "كود خصم نمشي")
    assert out["text_source"] == "html"
    assert out["main_words"] is None
    assert out["keyword_hits"] == 3  # the whole page, headings included


def test_a_page_that_cannot_be_read_has_no_numbers(monkeypatch):
    from app.core.seo import inspect as mod
    monkeypatch.setattr(mod, "fetch", lambda *a, **k: {
        "final_url": "http://127.0.0.1/", "status": None, "html": "",
        "load_ms": 0, "redirect_chain": [], "error": "unsafe_url"})
    out = mod.inspect("http://127.0.0.1/")
    assert out["error"] == "unsafe_url"
    assert out["word_count"] is None and out["title_len"] is None
    assert out["keyword_density"] is None


def test_an_empty_url_is_its_own_error():
    from app.core.seo.inspect import inspect
    assert inspect("   ")["error"] == "no_url"


def test_a_url_without_a_scheme_is_made_https(monkeypatch):
    from app.core.seo import inspect as mod
    seen = {}

    def fake(client, url, **k):
        seen["url"] = url
        return OK

    monkeypatch.setattr(mod, "fetch", fake)
    mod.inspect("couponatkom.com/x")
    assert seen["url"] == "https://couponatkom.com/x"


def test_the_screen_shows_the_measured_values(monkeypatch):
    from app.core.seo import inspect as mod
    pid = _setup("insp-page@test")
    monkeypatch.setattr(mod, "fetch", lambda *a, **k: OK)
    r = client.get(f"/projects/{pid}/inspector",
                   params={"url": "https://couponatkom.com/namshi/", "keyword": "كود خصم نمشي"})
    assert r.status_code == 200
    assert "أدوات الصفحة" in r.text
    assert "كود خصم نمشي" in r.text
    assert "123 مللي ثانية" in r.text
    assert "2 صورة · 1 بدون alt" in r.text


def test_the_screen_explains_a_failed_fetch(monkeypatch):
    from app.core.seo import inspect as mod
    pid = _setup("insp-fail@test")
    monkeypatch.setattr(mod, "fetch", lambda *a, **k: {
        "final_url": "", "status": None, "html": "", "load_ms": 0,
        "redirect_chain": [], "error": "network"})
    r = client.get(f"/projects/{pid}/inspector", params={"url": "https://x.test/"})
    assert r.status_code == 200
    assert "تعذّر الوصول إلى الصفحة" in r.text


def test_the_json_api_returns_the_same_measurement(monkeypatch):
    from app.core.seo import inspect as mod
    pid = _setup("insp-api@test")
    monkeypatch.setattr(mod, "fetch", lambda *a, **k: OK)
    r = client.get(f"/projects/{pid}/inspector.json",
                   params={"url": "https://couponatkom.com/namshi/"})
    assert r.status_code == 200
    body = r.json()
    assert body["title"] == "كود خصم نمشي"
    assert body["source"] == "html"
    assert body["keyword_density"] is None  # no keyword asked for, so no density


def test_the_api_refuses_without_a_url():
    pid = _setup("insp-nourl@test")
    r = client.get(f"/projects/{pid}/inspector.json")
    assert r.status_code == 400

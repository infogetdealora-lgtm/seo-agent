"""Alt auto-fix: suggestions from file names, proposals from a crawl, and the
WordPress media alt write (spec item ب8, full version)."""
import httpx
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.core.changes import altfix
from app.core.connectors.wordpress import WordPressConnector, WordPressError
from app.db.models import Base, Change, CrawlRun, Page, Project


@pytest.fixture()
def db():
    eng = create_engine("sqlite://")
    Base.metadata.create_all(eng)
    s = sessionmaker(bind=eng)()
    s.add(Project(id=1, user_id=1, name="p", base_url="https://example.com",
                  default_language="ar"))
    s.add(CrawlRun(id=9, project_id=1, status="done", pages_count=2))
    s.commit()
    yield s
    s.close()


def test_alt_from_src_cleans_names():
    assert altfix.alt_from_src("https://x.com/storage/uploads/settings/logo.webp") == "logo"
    assert altfix.alt_from_src("https://x.com/img/white-black-friday-banner-900x400.jpg") == \
        "white black friday banner"
    assert altfix.alt_from_src("https://x.com/img/IMG_2043.JPG") == ""
    assert altfix.alt_from_src("") == ""


def test_suggest_anchors_to_page_title():
    out = altfix.suggest("https://x.com/product-cover-300.jpg", "مكتبة الكويت | كتب عربية")
    assert "product cover" in out and "مكتبة الكويت" in out


def test_suggest_does_not_repeat_the_title():
    out = altfix.suggest("https://x.com/books-category.jpg", "books category")
    assert out == "books category"


def test_propose_for_run_creates_one_change_per_image(db):
    db.add(Page(crawl_run_id=9, url="https://example.com/a", title="صفحة أ",
                extras={"images_missing_alt": [
                    {"src": "https://example.com/img/hero-banner-900.jpg"},
                    {"src": "https://example.com/img/product-shot.png"},
                    {"src": ""}]}))
    db.commit()
    project = db.query(Project).filter_by(id=1).first()
    made = altfix.propose_for_run(db, project, 9)
    assert made == 2
    rows = db.query(Change).filter_by(entity_type="image").all()
    assert {r.entity_id for r in rows} == {
        "https://example.com/img/hero-banner-900.jpg",
        "https://example.com/img/product-shot.png"}
    assert all(r.field == "alt" and r.status == "proposed" and r.after for r in rows)
    # a second run refreshes instead of duplicating
    assert altfix.propose_for_run(db, project, 9) == 2
    assert db.query(Change).count() == 2
    assert altfix.still_missing(db, 1) == 2


def _wp(handler):
    return WordPressConnector("https://site.test", "u", "p",
                              client=httpx.Client(transport=httpx.MockTransport(handler)))


def test_wordpress_resolves_media_and_writes_alt():
    calls = []

    def handler(req):
        calls.append((req.method, req.url.path, req.url.params.get("search")))
        if req.url.path.endswith("/media"):
            return httpx.Response(200, json=[
                {"id": 41, "source_url": "https://site.test/wp-content/uploads/2026/01/hero.jpg"},
                {"id": 42, "source_url": "https://site.test/wp-content/uploads/2026/01/other.jpg"}])
        body = req.read().decode()
        assert '"alt_text"' in body
        return httpx.Response(200, json={"id": 41, "alt_text": "hero banner"})

    out = _wp(handler).update_entity("https://site.test/wp-content/uploads/2026/01/hero.jpg",
                                     {"alt": "hero banner"})
    assert out == {"id": 41, "alt": "hero banner"}
    assert calls[0][0] == "GET" and calls[0][2] == "hero"


def test_wordpress_refuses_unknown_image():
    def handler(req):
        if req.url.path.endswith("/media"):
            return httpx.Response(200, json=[])
        return httpx.Response(200, json={})
    with pytest.raises(WordPressError):
        _wp(handler).update_entity("https://site.test/nope.jpg", {"alt": "x"})

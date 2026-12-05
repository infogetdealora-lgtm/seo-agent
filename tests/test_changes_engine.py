"""Change engine + WordPress connector (Phase 3 core).

The rule these tests protect: nothing reaches a client site unless the change
was approved, and every applied change can be verified and rolled back.
"""
import json as _json

import httpx
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.core.changes import engine
from app.core.connectors.manual import ManualConnector
from app.core.connectors.wordpress import WordPressConnector, WordPressError
from app.db.models import Base, Change, Project


@pytest.fixture()
def db():
    eng = create_engine("sqlite://")
    Base.metadata.create_all(eng)
    s = sessionmaker(bind=eng)()
    s.add(Project(id=1, user_id=1, name="p", base_url="https://example.com"))
    s.commit()
    yield s
    s.close()


class FakeConnector:
    def __init__(self):
        self.store = {"12": {"title": "Old title", "meta_description": "old"}}
        self.writes = []

    def get_entity(self, entity_id):
        return dict(self.store[str(entity_id)])

    def update_entity(self, entity_id, fields):
        self.writes.append((entity_id, dict(fields)))
        self.store[str(entity_id)].update(fields)
        return self.get_entity(entity_id)


def test_full_lifecycle(db):
    c = engine.propose(db, 1, "post", 12, "title", "Old title", "New title",
                       "عنوان أطول من المسموح")
    assert c.status == "proposed" and c.reason_ar
    conn = FakeConnector()
    engine.approve(db, c, "qa-a@zuhoor.dev")
    assert c.status == "approved" and c.approved_by == "qa-a@zuhoor.dev"
    engine.apply(db, c, conn)
    assert c.status == "applied" and c.applied_at is not None
    assert conn.writes == [("12", {"title": "New title"})]  # entity ids are stored as text
    assert engine.verify(db, c, conn) is True
    assert c.status == "verified" and c.verified_at is not None
    engine.rollback(db, c, conn)
    assert c.status == "rolled_back"
    assert conn.store["12"]["title"] == "Old title"


def test_apply_refuses_unapproved(db):
    c = engine.propose(db, 1, "post", 12, "title", "Old title", "New title")
    with pytest.raises(engine.ChangeError):
        engine.apply(db, c, FakeConnector())
    assert c.status == "proposed"


def test_no_change_is_noop(db):
    assert engine.propose(db, 1, "post", 12, "title", "Same", "Same ") is None


def test_one_pending_proposal_per_field(db):
    a = engine.propose(db, 1, "post", 12, "title", "Old", "First")
    b = engine.propose(db, 1, "post", 12, "title", "Old", "Second")
    assert a.id == b.id and b.after == "Second"
    assert db.query(Change).count() == 1


def test_verify_reports_mismatch(db):
    c = engine.propose(db, 1, "post", 12, "title", "Old title", "Wanted")
    conn = FakeConnector()
    engine.approve(db, c, "me")
    engine.apply(db, c, conn)
    conn.store["12"]["title"] = "something else"  # site edited it afterwards
    assert engine.verify(db, c, conn) is False
    assert c.status == "applied"


def test_manual_connector_refuses_writes(db):
    c = engine.propose(db, 1, "post", 12, "title", "Old", "New")
    engine.approve(db, c, "me")
    with pytest.raises(engine.ChangeError):
        engine.apply(db, c, ManualConnector("https://example.com"))


def test_csv_export(db):
    engine.propose(db, 1, "post", 12, "title", "Old", "New", "سبب")
    csv_text = engine.export_csv(db, 1)
    assert "entity_id" in csv_text.splitlines()[0]
    assert "New" in csv_text and "سبب" in csv_text


def _wp(handler):
    return WordPressConnector("https://site.test", "u", "p",
                              client=httpx.Client(transport=httpx.MockTransport(handler)))


def test_wordpress_get_entity_reads_yoast_meta():
    def handler(req):
        assert req.url.path == "/wp-json/wp/v2/posts/12"
        return httpx.Response(200, json={"id": 12, "title": {"raw": "T"},
                                         "excerpt": {"raw": "E"},
                                         "meta": {"_yoast_wpseo_metadesc": "MD"}})
    got = _wp(handler).get_entity(12)
    assert {k: got[k] for k in ("id", "title", "excerpt", "meta_description")} == {
        "id": 12, "title": "T", "excerpt": "E", "meta_description": "MD"}
    assert got["seo_title"] == "" and got["slug"] == "" and got["content"] == ""


def test_wordpress_get_entity_reads_aioseo_title():
    """The title Google shows lives in the SEO plugin, not only in the post title."""

    def handler(req):
        if req.url.path == "/wp-json/aioseo/v1/post":
            return httpx.Response(200, json={"success": True,
                                             "data": {"currentPost": {"title": "SEO T"}}})
        return httpx.Response(200, json={"id": 12, "title": {"raw": "T"},
                                         "excerpt": {"raw": ""}, "meta": {}})
    assert _wp(handler).get_entity(12)["seo_title"] == "SEO T"


def test_wordpress_seo_title_write_round_trip():
    state = {"title": "Old SEO"}

    def handler(req):
        if req.url.path == "/wp-json/aioseo/v1/post":
            if req.method == "POST":
                state["title"] = _json.loads(req.read().decode()).get("title", state["title"])
                return httpx.Response(200, json={"success": True})
            return httpx.Response(200, json={"success": True,
                                             "data": {"currentPost": {"title": state["title"]}}})
        return httpx.Response(200, json={"id": 12, "title": {"raw": "T"},
                                         "excerpt": {"raw": ""}, "meta": {}})
    out = _wp(handler).update_entity(12, {"seo_title": "New SEO"})
    assert out["seo_title"] == "New SEO"


def test_wordpress_refuses_unregistered_meta():
    def handler(req):
        if req.method == "POST":
            return httpx.Response(200, json={"id": 12})
        return httpx.Response(200, json={"id": 12, "title": {"raw": "T"},
                                         "excerpt": {"raw": "E"}, "meta": {}})
    with pytest.raises(WordPressError):
        _wp(handler).update_entity(12, {"meta_description": "new"})


def test_wordpress_title_write_round_trip():
    state = {"title": "Old"}

    def handler(req):
        if req.method == "POST":
            body = _json.loads(req.read().decode())
            state["title"] = body.get("title", state["title"])
            return httpx.Response(200, json={"id": 12})
        return httpx.Response(200, json={"id": 12, "title": {"raw": state["title"]},
                                         "excerpt": {"raw": ""}, "meta": {}})
    out = _wp(handler).update_entity(12, {"title": "New"})
    assert out["title"] == "New"


def test_wordpress_rejects_unknown_field():
    with pytest.raises(WordPressError):
        _wp(lambda req: httpx.Response(200, json={})).update_entity(12, {"canonical": "x"})


def test_wordpress_writes_slug_and_content_and_verifies():
    """Slug and body content are writable, and verify() reads them back."""
    state = {"slug": "old-slug", "content": "<p>old</p>"}

    def handler(req):
        if req.method == "POST":
            body = _json.loads(req.read().decode())
            state.update({k: body[k] for k in ("slug", "content") if k in body})
            return httpx.Response(200, json={"id": 12})
        return httpx.Response(200, json={"id": 12, "title": {"raw": "T"},
                                         "excerpt": {"raw": ""}, "meta": {},
                                         "slug": state["slug"],
                                         "content": {"raw": state["content"]}})
    wp = _wp(handler)
    wp.allow_advanced = True     # the owner unlocked advanced fields
    wp.update_entity(12, {"slug": "new-slug", "content": "<p>new</p>"})
    got = wp.get_entity(12)
    assert got["slug"] == "new-slug"
    assert got["content"] == "<p>new</p>"


class RefusingConnector(FakeConnector):
    """A site that refuses the write outright."""

    def update_entity(self, entity_id, fields):
        raise WordPressError("http 403")


class IgnoringConnector(FakeConnector):
    """A site that answers 200 but keeps the value it had."""

    def update_entity(self, entity_id, fields):
        self.writes.append((entity_id, dict(fields)))


def test_rollback_reports_a_refused_write(db):
    c = engine.propose(db, 1, "post", 12, "title", "Old title", "New title")
    conn = FakeConnector()
    engine.approve(db, c, "qa@zuhoor.dev")
    engine.apply(db, c, conn)
    with pytest.raises(engine.ChangeError):
        engine.rollback(db, c, RefusingConnector())
    assert c.status == "applied"  # not marked rolled back when the site refused


def test_rollback_reports_a_silently_ignored_write(db):
    c = engine.propose(db, 1, "post", 12, "title", "Old title", "New title")
    conn = FakeConnector()
    engine.approve(db, c, "qa@zuhoor.dev")
    engine.apply(db, c, conn)
    ign = IgnoringConnector()
    ign.store = conn.store  # same site, so the read sees the applied value
    with pytest.raises(engine.ChangeError):
        engine.rollback(db, c, ign)
    assert c.status == "applied"


def test_rollback_refuses_to_blank_page_content(db):
    c = engine.propose(db, 1, "post", 12, "content", "", "<p>new body</p>")
    conn = FakeConnector()
    conn.store["12"]["content"] = "<p>new body</p>"
    engine.approve(db, c, "qa@zuhoor.dev")
    engine.apply(db, c, conn)
    with pytest.raises(engine.ChangeError):
        engine.rollback(db, c, conn)
    assert c.status == "applied"
    assert conn.store["12"]["content"] == "<p>new body</p>"

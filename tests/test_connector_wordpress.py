"""WordPress connector: connect, test, one real write, and the loud refusals.

The connector is what turns an approved change into a real edit on the owner's
site, so the parts that matter are: it authenticates, it writes only the fields
it promises, it reads the page back instead of assuming the write landed, and
it refuses instead of pretending when the site will not take the field.
"""
import json

import httpx

from app.core.connectors.wordpress import WordPressConnector


def _client(handler):
    return httpx.Client(transport=httpx.MockTransport(handler))


def test_connection_names_the_signed_in_user():
    def handler(request):
        assert request.url.path == "/wp-json/wp/v2/users/me"
        return httpx.Response(200, json={"name": "أحمد"}, headers={"content-type": "application/json"})
    out = WordPressConnector("https://shop.test", "u", "p", client=_client(handler)).test_connection()
    assert out == {"ok": True, "user": "أحمد"}


def test_connection_reports_a_rejected_password_instead_of_crashing():
    def handler(request):
        return httpx.Response(401, json={"code": "rest_cannot_read"})
    out = WordPressConnector("https://shop.test", "u", "bad", client=_client(handler)).test_connection()
    assert out["ok"] is False and out["error"] == "auth"


def test_one_title_write_goes_to_the_post_and_is_read_back():
    state = {"title": "قديم"}

    def handler(request):
        if request.url.path.endswith("/users/me"):
            return httpx.Response(200, json={"name": "u"}, headers={"content-type": "application/json"})
        if request.method == "POST" and request.url.path == "/wp-json/wp/v2/posts/12":
            state["title"] = json.loads(request.content)["title"]
            return httpx.Response(200, json={"id": 12})
        if request.method == "GET" and request.url.path == "/wp-json/wp/v2/posts/12":
            return httpx.Response(200, json={"id": 12, "title": {"raw": state["title"]},
                                             "excerpt": {"raw": ""}, "slug": "s",
                                             "content": {"raw": ""}, "meta": {}})
        if request.url.path.startswith("/wp-json/aioseo"):
            return httpx.Response(404)
        return httpx.Response(404)

    conn = WordPressConnector("https://shop.test", "u", "p", client=_client(handler))
    got = conn.update_entity(12, {"title": "عنوان جديد"})
    assert state["title"] == "عنوان جديد"
    assert got["title"] == "عنوان جديد"


def test_a_meta_description_the_site_drops_is_refused_loudly():
    def handler(request):
        if request.method == "POST":
            return httpx.Response(200, json={"id": 12})
        return httpx.Response(200, json={"id": 12, "title": {"raw": "t"}, "excerpt": {"raw": ""},
                                         "slug": "s", "content": {"raw": ""}, "meta": {}})

    conn = WordPressConnector("https://shop.test", "u", "p", client=_client(handler))
    try:
        conn.update_entity(12, {"meta_description": "وصف"})
    except Exception as exc:  # noqa: BLE001
        assert "not exposed to REST" in str(exc)
    else:
        raise AssertionError("a dropped meta_description must not look applied")


def test_advanced_fields_stay_locked_until_the_owner_unlocks_them():
    conn = WordPressConnector("https://shop.test", "u", "p", client=_client(lambda r: httpx.Response(500)))
    for field in ("slug", "content"):
        try:
            conn.update_entity(12, {field: "x"})
        except Exception as exc:  # noqa: BLE001
            assert "advanced field locked" in str(exc)
        else:
            raise AssertionError(f"{field} must be locked by default")
    caps = conn.capabilities()
    assert caps["advanced_enabled"] is False
    assert set(caps["fields"]) >= {"title", "excerpt", "meta_description", "seo_title"}

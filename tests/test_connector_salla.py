"""Feature 52 -> the Salla connector.

Salla's docs give the shape this is built on: base https://api.salla.dev/admin/v2,
Authorization: Bearer, PUT /products/{id} with metadata_title /
metadata_description. The connector proves the token with a read, refuses an
advanced field until the owner unlocks it, and raises when a write does not
stick.
"""
import json

import httpx
import pytest

from app.core.connectors.salla import SallaConnector, SallaError

TOKEN = "salla_access_token"
BASE = "https://api.salla.dev/admin/v2"


class FakeSalla:
    def __init__(self, status=200):
        self.status = status
        self.product = {"id": 7, "name": "Old name", "description": "<p>Old body</p>",
                        "metadata": {"title": "Old SEO", "description": "Old meta"}}
        self.calls = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.calls.append((request.method, request.url.path))
        if self.status == 401 or request.headers.get("Authorization") != f"Bearer {TOKEN}":
            return httpx.Response(401, json={"status": 401, "success": False,
                                             "error": {"code": "Unauthorized"}})
        path = request.url.path.replace("/admin/v2", "")
        if path == "/products":
            return httpx.Response(200, json={"status": 200, "success": True,
                                             "data": [self.product],
                                             "pagination": {"total": 1, "currentPage": 1}})
        if path == "/products/7":
            if request.method == "GET":
                return httpx.Response(200, json={"status": 200, "success": True,
                                                 "data": self.product})
            body = json.loads(request.content or b"{}")
            if "name" in body:
                self.product["name"] = body["name"]
            if "description" in body:
                self.product["description"] = body["description"]
            if "metadata_title" in body:
                self.product["metadata"]["title"] = body["metadata_title"]
            if "metadata_description" in body:
                self.product["metadata"]["description"] = body["metadata_description"]
            return httpx.Response(200, json={"status": 200, "success": True,
                                             "data": self.product})
        return httpx.Response(404, json={"status": 404, "success": False})


def connector(fake, **kw):
    return SallaConnector(TOKEN, client=httpx.Client(transport=httpx.MockTransport(fake.handler)), **kw)


def test_the_token_is_proven_with_a_read_of_products():
    fake = FakeSalla()
    got = connector(fake).test_connection()
    assert got["ok"] is True and got["products"] == 1
    assert fake.calls == [("GET", "/admin/v2/products")]


def test_a_rejected_token_is_named_auth_not_a_crash():
    assert connector(FakeSalla(status=401)).test_connection() == {"ok": False, "error": "auth"}


def test_a_network_failure_is_reported_not_raised():
    def boom(request):
        raise httpx.ConnectError("refused")

    c = SallaConnector(TOKEN, client=httpx.Client(transport=httpx.MockTransport(boom)))
    assert c.test_connection() == {"ok": False, "error": "network"}


def test_the_seo_fields_are_read_from_metadata():
    got = connector(FakeSalla()).get_entity(7)
    assert got["title"] == "Old name"
    assert got["seo_title"] == "Old SEO"
    assert got["meta_description"] == "Old meta"


def test_the_title_and_the_two_seo_fields_are_written_and_read_back():
    fake = FakeSalla()
    got = connector(fake).update_entity(7, {"title": "اسم جديد",
                                            "seo_title": "عنوان سيو",
                                            "meta_description": "وصف تعريفي"})
    assert fake.product["name"] == "اسم جديد"
    assert fake.product["metadata"] == {"title": "عنوان سيو", "description": "وصف تعريفي"}
    assert got["title"] == "اسم جديد" and got["seo_title"] == "عنوان سيو"


def test_the_description_is_an_advanced_field_and_is_refused_until_unlocked():
    fake = FakeSalla()
    with pytest.raises(SallaError, match="advanced field locked"):
        connector(fake).update_entity(7, {"content": "<p>new</p>"})
    assert fake.product["description"] == "<p>Old body</p>"

    got = connector(fake, allow_advanced=True).update_entity(7, {"content": "<p>new</p>"})
    assert got["content"] == "<p>new</p>"


def test_an_unknown_field_is_refused_by_name():
    with pytest.raises(SallaError, match="field not writable: price"):
        connector(FakeSalla()).update_entity(7, {"price": "10"})


def test_a_write_that_does_not_stick_raises_instead_of_pretending():
    class Deaf(FakeSalla):
        def handler(self, request):
            if request.method == "PUT":
                return httpx.Response(200, json={"status": 200, "success": True, "data": {}})
            return super().handler(request)

    with pytest.raises(SallaError, match="did not stick"):
        connector(Deaf()).update_entity(7, {"seo_title": "عنوان لن يثبت"})

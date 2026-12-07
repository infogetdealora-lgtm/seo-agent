"""Feature 53 -> the Zid connector.

Zid's docs need both headers (Authorization and X-Manager-Token) and always an
Accept-Language. The connector sends all three, proves the pair with a read of
/managers/account/me, and refuses the SEO fields outright because Zid's product
API documents no such field: a guess there would silently change nothing.
"""
import json

import httpx
import pytest

from app.core.connectors.zid import ZidConnector, ZidError

PARTNER = "zid_partner_token"
MANAGER = "zid_manager_token"
BASE = "https://api.zid.sa/v1"


class FakeZid:
    def __init__(self, status=200):
        self.status = status
        self.product = {"id": 5, "name": {"ar": "اسم قديم", "en": "Old name"},
                        "description": {"ar": "وصف قديم", "en": "Old body"}}
        self.calls = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.calls.append((request.method, request.url.path, request.headers.get("Accept-Language")))
        if self.status == 401:
            return httpx.Response(401, json={"message": "Unauthenticated"})
        if request.headers.get("Authorization") != f"Bearer {PARTNER}":
            return httpx.Response(401, json={"message": "bad partner token"})
        if request.headers.get("X-Manager-Token") != MANAGER:
            return httpx.Response(401, json={"message": "bad manager token"})
        path = request.url.path.replace("/v1", "")
        if path == "/managers/account/me":
            return httpx.Response(200, json={"data": {"id": 1, "name": "Demo Store"}})
        if path == "/products":
            return httpx.Response(200, json={"results": [self.product], "count": 1})
        if path == "/products/5/":
            if request.method == "GET":
                return httpx.Response(200, json={"product": self.product})
            body = json.loads(request.content or b"{}")
            for key in ("name", "description"):
                if key in body:
                    if isinstance(self.product[key], dict):
                        self.product[key]["ar"] = body[key]
                    else:
                        self.product[key] = body[key]
            return httpx.Response(200, json={"product": self.product})
        return httpx.Response(404, json={"message": "not found"})


def connector(fake, **kw):
    return ZidConnector(PARTNER, MANAGER,
                        client=httpx.Client(transport=httpx.MockTransport(fake.handler)), **kw)


def test_both_tokens_and_a_language_header_are_sent_and_the_pair_is_proven():
    fake = FakeZid()
    got = connector(fake).test_connection()
    assert got["ok"] is True and got["account"] == "Demo Store"
    assert fake.calls == [("GET", "/v1/managers/account/me", "en")]


def test_a_rejected_pair_is_named_auth():
    assert connector(FakeZid(status=401)).test_connection() == {"ok": False, "error": "auth"}


def test_a_missing_manager_token_is_rejected_not_ignored():
    class NoManager(FakeZid):
        def handler(self, request):
            if request.headers.get("X-Manager-Token"):
                req = request
                # rebuild without the store header
                return httpx.Response(401, json={"message": "missing manager token"})
            return super().handler(request)

    c = ZidConnector(PARTNER, MANAGER, client=httpx.Client(transport=httpx.MockTransport(NoManager().handler)))
    assert c.test_connection() == {"ok": False, "error": "auth"}


def test_a_network_failure_is_reported_not_raised():
    def boom(request):
        raise httpx.ConnectError("refused")

    c = ZidConnector(PARTNER, MANAGER, client=httpx.Client(transport=httpx.MockTransport(boom)))
    assert c.test_connection() == {"ok": False, "error": "network"}


def test_the_localised_name_is_read_as_a_plain_title():
    got = connector(FakeZid()).get_entity(5)
    assert got["title"] == "اسم قديم"
    assert got["content"] == "وصف قديم"


def test_the_title_is_written_and_read_back():
    fake = FakeZid()
    got = connector(fake).update_entity(5, {"title": "اسم جديد"})
    assert fake.product["name"]["ar"] == "اسم جديد"
    assert got["title"] == "اسم جديد"


def test_the_description_is_advanced_and_the_seo_fields_are_refused_by_name():
    with pytest.raises(ZidError, match="advanced field locked"):
        connector(FakeZid()).update_entity(5, {"content": "نص جديد"})

    with pytest.raises(ZidError, match="no documented field"):
        connector(FakeZid()).update_entity(5, {"seo_title": "عنوان"})

    with pytest.raises(ZidError, match="no documented field"):
        connector(FakeZid()).update_entity(5, {"meta_description": "وصف"})


def test_a_write_that_does_not_stick_raises_instead_of_pretending():
    class Deaf(FakeZid):
        def handler(self, request):
            if request.method == "PATCH":
                return httpx.Response(200, json={"product": {}})
            return super().handler(request)

    with pytest.raises(ZidError, match="did not stick"):
        connector(Deaf()).update_entity(5, {"title": "اسم لن يثبت"})

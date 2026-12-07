"""Feature 51 -> the Shopify connector.

The connector is held to the same rules as WordPress: it proves the token with
a read before it is trusted, it writes only the fields that change what Google
shows, it refuses an advanced field until the owner unlocks it, and it raises
when a write does not stick instead of reporting a success that never happened.
"""
import json

import httpx
import pytest

from app.core.connectors.shopify import ShopifyConnector, ShopifyError, normalise_domain

SHOP = "demo-shop.myshopify.com"
TOKEN = "shpat_example"
BASE = f"https://{SHOP}/admin/api/2024-10"


class FakeShopify:
    """A minimal Admin API: one product, metafields, and honest status codes."""

    def __init__(self, status=200):
        self.status = status
        self.product = {"id": 11, "title": "Old title", "handle": "old-handle",
                        "body_html": "<p>Old body</p>"}
        self.metafields = []
        self.calls = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.calls.append((request.method, request.url.path))
        if self.status == 401:
            return httpx.Response(401, json={"errors": "Invalid API key"})
        if request.headers.get("X-Shopify-Access-Token") != TOKEN:
            return httpx.Response(401, json={"errors": "Invalid API key"})
        path = request.url.path.replace("/admin/api/2024-10", "")
        if path == "/shop.json":
            return httpx.Response(200, json={"shop": {"name": "Demo Shop", "domain": SHOP}})
        if path == "/products.json":
            return httpx.Response(200, json={"products": [self.product]})
        if path == "/products/11.json":
            if request.method == "GET":
                return httpx.Response(200, json={"product": self.product})
            body = json.loads(request.content or b"{}").get("product") or {}
            for k in ("title", "handle", "body_html"):
                if k in body:
                    self.product[k] = body[k]
            return httpx.Response(200, json={"product": self.product})
        if path == "/metafields.json":
            if request.method == "GET":
                owner = request.url.params.get("metafield[owner_id]")
                rows = [m for m in self.metafields if str(m["owner_id"]) == str(owner)]
                return httpx.Response(200, json={"metafields": rows})
            body = json.loads(request.content or b"{}").get("metafield") or {}
            body["id"] = 900 + len(self.metafields)
            body.setdefault("type", "single_line_text_field")
            self.metafields.append(body)
            return httpx.Response(201, json={"metafield": body})
        if path.startswith("/metafields/"):
            mid = int(path.split("/")[2].split(".")[0])
            body = json.loads(request.content or b"{}").get("metafield") or {}
            for m in self.metafields:
                if m["id"] == mid:
                    m.update(body)
                    return httpx.Response(200, json={"metafield": m})
            return httpx.Response(404, json={"errors": "not found"})
        return httpx.Response(404, json={"errors": "no route"})


def connector(fake, **kw):
    return ShopifyConnector(SHOP, TOKEN,
                            client=httpx.Client(transport=httpx.MockTransport(fake.handler)),
                            **kw)


def test_the_token_is_proven_by_a_read_before_anything_else():
    fake = FakeShopify()
    got = connector(fake).test_connection()
    assert got["ok"] is True and got["shop"] == "Demo Shop"
    assert fake.calls == [("GET", "/admin/api/2024-10/shop.json")]


def test_a_bad_token_and_a_wrong_shop_are_told_apart():
    assert connector(FakeShopify(status=401)).test_connection() == {"ok": False, "error": "auth"}

    def not_found(request):
        return httpx.Response(404, json={"errors": "Not Found"})

    wrong = ShopifyConnector("nope.myshopify.com", TOKEN,
                             client=httpx.Client(transport=httpx.MockTransport(not_found)))
    assert wrong.test_connection() == {"ok": False, "error": "shop"}


def test_a_network_failure_is_reported_not_raised():
    def boom(request):
        raise httpx.ConnectError("refused")

    c = ShopifyConnector(SHOP, TOKEN, client=httpx.Client(transport=httpx.MockTransport(boom)))
    assert c.test_connection() == {"ok": False, "error": "network"}


def test_pasted_urls_are_reduced_to_the_shop_host():
    assert normalise_domain("https://demo-shop.myshopify.com/admin") == SHOP
    assert normalise_domain(" demo-shop.myshopify.com ") == SHOP


def test_the_title_is_written_and_read_back():
    fake = FakeShopify()
    got = connector(fake).update_entity(11, {"title": "كود خصم نون"})
    assert fake.product["title"] == "كود خصم نون"
    assert got["title"] == "كود خصم نون"


def test_the_meta_description_goes_to_the_global_metafield_and_reads_back():
    fake = FakeShopify()
    got = connector(fake).update_entity(11, {"meta_description": "وصف تعريفي جديد"})
    assert [m["key"] for m in fake.metafields] == ["description_tag"]
    assert fake.metafields[0]["namespace"] == "global"
    assert got["meta_description"] == "وصف تعريفي جديد"

    # a second write updates the same metafield instead of piling up rows
    connector(fake).update_entity(11, {"meta_description": "وصف ثانٍ"})
    assert len(fake.metafields) == 1 and fake.metafields[0]["value"] == "وصف ثانٍ"


def test_an_advanced_field_is_refused_until_the_owner_unlocks_it():
    fake = FakeShopify()
    with pytest.raises(ShopifyError, match="advanced field locked"):
        connector(fake).update_entity(11, {"slug": "new-handle"})
    assert fake.product["handle"] == "old-handle"   # nothing was written

    got = connector(fake, allow_advanced=True).update_entity(11, {"slug": "new-handle"})
    assert got["handle"] == "new-handle"


def test_an_unknown_field_is_refused_by_name():
    with pytest.raises(ShopifyError, match="field not writable: price"):
        connector(FakeShopify()).update_entity(11, {"price": "10"})


def test_a_metafield_that_does_not_stick_raises_instead_of_pretending():
    class Deaf(FakeShopify):
        def handler(self, request):
            if request.method == "PUT" and "/metafields/" in request.url.path:
                return httpx.Response(200, json={"metafield": {}})   # silently ignored
            return super().handler(request)

    deaf = Deaf()
    # an existing metafield makes the write a PUT, which is the call that lies
    deaf.metafields.append({"id": 901, "namespace": "global", "key": "title_tag",
                            "value": "عنوان قديم", "owner_id": 11,
                            "type": "single_line_text_field"})
    with pytest.raises(ShopifyError, match="did not stick"):
        connector(deaf).update_entity(11, {"seo_title": "عنوان جديد"})

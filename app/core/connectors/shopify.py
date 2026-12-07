"""Shopify connector (feature 51).

Auth is a custom-app Admin API access token sent in the
X-Shopify-Access-Token header. Nothing here guesses a scope: a token that
cannot read products says so, and a write the token is not allowed to make
raises instead of looking like it worked.

The write surface is deliberately narrow. Title, SEO title and meta
description are the fields that change what Google shows. The handle (the
URL) and the body stay locked until the owner unlocks advanced fields,
because a new handle 404s the old address without a redirect.
"""
from __future__ import annotations

import httpx

from .base import Connector

TIMEOUT = 20.0
API_VERSION = "2024-10"

# Shopify keeps the SEO title and description in metafields on the
# "global" namespace; the definition key is what the Admin API writes.
SEO_TITLE_KEY = "title_tag"
SEO_DESCRIPTION_KEY = "description_tag"


class ShopifyError(Exception):
    pass


def normalise_domain(value: str) -> str:
    """Accept a pasted URL or a bare domain and keep just the host."""
    host = (value or "").strip().lower()
    for prefix in ("https://", "http://"):
        if host.startswith(prefix):
            host = host[len(prefix):]
    host = host.split("/")[0].strip()
    return host


class ShopifyConnector(Connector):
    def __init__(self, shop_domain: str, access_token: str,
                 client: httpx.Client | None = None,
                 allow_advanced: bool = False):
        self.shop = normalise_domain(shop_domain)
        self.token = access_token
        self._client = client
        self.allow_advanced = allow_advanced

    # ---- plumbing -------------------------------------------------------
    def _headers(self) -> dict:
        return {"X-Shopify-Access-Token": self.token,
                "Content-Type": "application/json"}

    def _url(self, path: str) -> str:
        return f"https://{self.shop}/admin/api/{API_VERSION}{path}"

    def _get(self, path: str, params: dict | None = None) -> httpx.Response:
        if self._client is not None:
            return self._client.get(self._url(path), params=params, headers=self._headers())
        with httpx.Client(timeout=TIMEOUT) as c:
            return c.get(self._url(path), params=params, headers=self._headers())

    def _put(self, path: str, payload: dict) -> httpx.Response:
        if self._client is not None:
            return self._client.put(self._url(path), json=payload, headers=self._headers())
        with httpx.Client(timeout=TIMEOUT) as c:
            return c.put(self._url(path), json=payload, headers=self._headers())

    def _post(self, path: str, payload: dict) -> httpx.Response:
        if self._client is not None:
            return self._client.post(self._url(path), json=payload, headers=self._headers())
        with httpx.Client(timeout=TIMEOUT) as c:
            return c.post(self._url(path), json=payload, headers=self._headers())

    # ---- interface ------------------------------------------------------
    def test_connection(self) -> dict:
        try:
            r = self._get("/shop.json")
        except httpx.HTTPError:
            return {"ok": False, "error": "network"}
        if r.status_code in (401, 403):
            return {"ok": False, "error": "auth"}
        if r.status_code == 404:
            # a wrong store address answers 404, not 401: say which it is
            return {"ok": False, "error": "shop"}
        if r.status_code >= 400:
            return {"ok": False, "error": f"http {r.status_code}"}
        shop = (r.json() or {}).get("shop") or {}
        return {"ok": True, "shop": shop.get("name") or "",
                "domain": shop.get("domain") or self.shop}

    def capabilities(self) -> dict:
        # the change engine's field names stay platform-neutral: slug is the
        # handle here, content is body_html
        return {"fields": ["title", "seo_title", "meta_description", "slug", "content"],
                "advanced_fields": ["slug", "content"],
                "advanced_enabled": bool(self.allow_advanced),
                "meta_description": "metafield global.description_tag"}

    def list_entities(self, type: str = "products", per_page: int = 20) -> list:
        r = self._get(f"/{type}.json", {"limit": min(int(per_page or 20), 250)})
        if r.status_code >= 400:
            raise ShopifyError(f"http {r.status_code}")
        key = type[:-1] if type.endswith("s") else type
        return (r.json() or {}).get(f"{key}s") or (r.json() or {}).get(type) or []

    def _metafields(self, product_id: str) -> list:
        r = self._get("/metafields.json", {"metafield[owner_id]": product_id,
                                           "metafield[owner_resource]": "product"})
        if r.status_code >= 400:
            return []
        return (r.json() or {}).get("metafields") or []

    def get_entity(self, entity_id) -> dict:
        pid = str(entity_id)
        r = self._get(f"/products/{pid}.json")
        if r.status_code == 404:
            raise ShopifyError("product not found")
        if r.status_code >= 400:
            raise ShopifyError(f"http {r.status_code}")
        product = (r.json() or {}).get("product") or {}
        found = {m.get("key"): m.get("value") for m in self._metafields(pid)
                 if m.get("namespace") == "global"}
        return {"id": product.get("id"), "title": product.get("title") or "",
                "handle": product.get("handle") or "",
                "body": product.get("body_html") or "",
                "seo_title": found.get(SEO_TITLE_KEY, "") or "",
                "meta_description": found.get(SEO_DESCRIPTION_KEY, "") or ""}

    def _write_metafield(self, product_id: str, key: str, value: str) -> None:
        existing = next((m for m in self._metafields(product_id)
                         if m.get("namespace") == "global" and m.get("key") == key), None)
        if existing:
            r = self._put(f"/metafields/{existing['id']}.json",
                          {"metafield": {"id": existing["id"], "value": value,
                                         "type": existing.get("type") or "single_line_text_field"}})
        else:
            r = self._post("/metafields.json",
                           {"metafield": {"namespace": "global", "key": key, "value": value,
                                          "type": "single_line_text_field",
                                          "owner_id": int(product_id),
                                          "owner_resource": "product"}})
        if r.status_code >= 400:
            raise ShopifyError(f"metafield {key} refused: http {r.status_code}")

    def update_entity(self, entity_id, fields: dict) -> dict:
        from app.core.changes.fields import is_advanced
        pid = str(entity_id)
        for field, value in fields.items():
            if is_advanced(field) and not self.allow_advanced:
                raise ShopifyError(
                    f"advanced field locked: {field} needs the owner to unlock "
                    "advanced fields for this project first")
            if field == "title":
                r = self._put(f"/products/{pid}.json", {"product": {"id": int(pid), "title": value}})
                if r.status_code >= 400:
                    raise ShopifyError(f"http {r.status_code}")
            elif field == "seo_title":
                self._write_metafield(pid, SEO_TITLE_KEY, value)
            elif field == "meta_description":
                self._write_metafield(pid, SEO_DESCRIPTION_KEY, value)
            elif field == "slug":
                r = self._put(f"/products/{pid}.json", {"product": {"id": int(pid), "handle": value}})
                if r.status_code >= 400:
                    raise ShopifyError(f"http {r.status_code}")
            elif field == "content":
                r = self._put(f"/products/{pid}.json", {"product": {"id": int(pid), "body_html": value}})
                if r.status_code >= 400:
                    raise ShopifyError(f"http {r.status_code}")
            else:
                raise ShopifyError(f"field not writable: {field}")
        got = self.get_entity(pid)
        # a metafield write the shop silently ignores must not read as success
        for field, key in (("seo_title", "seo_title"), ("meta_description", "meta_description")):
            if field in fields and (got.get(key) or "") != fields[field]:
                raise ShopifyError(f"{field} did not stick on this shop")
        return got

    def rollback(self, change_id: int) -> bool:  # pragma: no cover - engine drives this
        raise NotImplementedError("rollback goes through the change engine")

    def export_changes_csv(self) -> str:  # pragma: no cover - engine owns export
        raise NotImplementedError("export goes through the change engine")

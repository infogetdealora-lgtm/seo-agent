"""Zid connector (feature 53).

Verified against Zid's own docs:
  base URL   https://api.zid.sa/v1
  headers    Authorization: Bearer <partner token>  (required)
             X-Manager-Token: <store token>         (required for store data)
             Accept-Language: en | ar               (always send one)
  identity   GET /managers/account/me
  products   GET /products, PATCH /products/{product_id}/

What this connector does NOT do, on purpose: Zid's product PATCH takes a
localised name object, and the docs show no SEO title/description field on the
product resource. So seo_title and meta_description are refused by name rather
than guessed at, and every write is read back: a body Zid ignores raises
instead of reading as success.
"""
from __future__ import annotations

import httpx

from .base import Connector

TIMEOUT = 20.0
API_BASE = "https://api.zid.sa/v1"


class ZidError(Exception):
    pass


class ZidConnector(Connector):
    def __init__(self, partner_token: str, manager_token: str,
                 client: httpx.Client | None = None,
                 allow_advanced: bool = False, base_url: str = API_BASE):
        self.partner_token = partner_token
        self.manager_token = manager_token
        self.base = (base_url or API_BASE).rstrip("/")
        self._client = client
        self.allow_advanced = allow_advanced

    # ---- plumbing -------------------------------------------------------
    def _headers(self) -> dict:
        # One value, three names: the store token is sent as X-Manager-Token.
        return {"Authorization": f"Bearer {self.partner_token}",
                "X-Manager-Token": self.manager_token,
                "Accept": "application/json",
                "Accept-Language": "en"}

    def _get(self, path: str, params: dict | None = None) -> httpx.Response:
        if self._client is not None:
            return self._client.get(f"{self.base}{path}", params=params, headers=self._headers())
        with httpx.Client(timeout=TIMEOUT) as c:
            return c.get(f"{self.base}{path}", params=params, headers=self._headers())

    def _patch(self, path: str, payload: dict) -> httpx.Response:
        if self._client is not None:
            return self._client.patch(f"{self.base}{path}", json=payload, headers=self._headers())
        with httpx.Client(timeout=TIMEOUT) as c:
            return c.patch(f"{self.base}{path}", json=payload, headers=self._headers())

    # ---- interface ------------------------------------------------------
    def test_connection(self) -> dict:
        try:
            r = self._get("/managers/account/me")
        except httpx.HTTPError:
            return {"ok": False, "error": "network"}
        if r.status_code in (401, 403):
            return {"ok": False, "error": "auth"}
        if r.status_code >= 400:
            return {"ok": False, "error": f"http {r.status_code}"}
        body = r.json() if r.content else {}
        data = (body.get("data") if isinstance(body, dict) else {}) or {}
        return {"ok": True, "account": data.get("name") or data.get("store_name") or ""}

    def capabilities(self) -> dict:
        return {"fields": ["title", "content"],
                "advanced_fields": ["content"],
                "advanced_enabled": bool(self.allow_advanced),
                "unsupported": ["seo_title", "meta_description"],
                "meta_description": "not documented on Zid's product API"}

    def list_entities(self, type: str = "products", per_page: int = 20) -> list:
        r = self._get("/products", {"page_size": min(int(per_page or 20), 50)})
        if r.status_code >= 400:
            raise ZidError(f"http {r.status_code}")
        body = r.json() or {}
        return body.get("results") or body.get("data") or []

    def get_entity(self, entity_id) -> dict:
        r = self._get(f"/products/{entity_id}/")
        if r.status_code == 404:
            raise ZidError("product not found")
        if r.status_code >= 400:
            raise ZidError(f"http {r.status_code}")
        body = r.json() or {}
        d = body.get("product") or body.get("data") or {}
        name = d.get("name")
        if isinstance(name, dict):
            name = name.get("ar") or name.get("en") or ""
        body_text = d.get("description")
        if isinstance(body_text, dict):
            body_text = body_text.get("ar") or body_text.get("en") or ""
        return {"id": d.get("id"), "title": name or "",
                "content": body_text or "",
                "seo_title": "", "meta_description": ""}

    def update_entity(self, entity_id, fields: dict) -> dict:
        from app.core.changes.fields import is_advanced
        payload: dict = {}
        for field, value in fields.items():
            if field in ("seo_title", "meta_description"):
                raise ZidError(
                    f"field not writable on Zid: {field} has no documented field "
                    "on the product API")
            if is_advanced(field) and not self.allow_advanced:
                raise ZidError(
                    f"advanced field locked: {field} needs the owner to unlock "
                    "advanced fields for this project first")
            if field == "title":
                payload["name"] = value
            elif field == "content":
                payload["description"] = value
            else:
                raise ZidError(f"field not writable: {field}")
        if not payload:
            return self.get_entity(entity_id)
        r = self._patch(f"/products/{entity_id}/", payload)
        if r.status_code >= 400:
            raise ZidError(f"http {r.status_code}")
        got = self.get_entity(entity_id)
        for field in ("title", "content"):
            if field in fields and (got.get(field) or "") != fields[field]:
                raise ZidError(f"{field} did not stick on this store")
        return got

    def rollback(self, change_id: int) -> bool:  # pragma: no cover - engine drives this
        raise NotImplementedError("rollback goes through the change engine")

    def export_changes_csv(self) -> str:  # pragma: no cover - engine owns export
        raise NotImplementedError("export goes through the change engine")

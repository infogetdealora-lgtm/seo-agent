"""Salla connector (feature 52).

Verified against Salla's own docs:
  base URL      https://api.salla.dev/admin/v2/
  auth          Authorization: Bearer <access token> (OAuth 2.0, 2-week tokens)
  products      GET /products, GET /products/{id}, PUT /products/{id}
  SEO fields    the update body carries metadata_title and metadata_description,
                which the product resource returns under metadata.title /
                metadata.description

The token is proven with a read of /products before anything is stored, and a
write that does not come back changed raises instead of reporting success.
"""
from __future__ import annotations

import httpx

from .base import Connector

TIMEOUT = 20.0
API_BASE = "https://api.salla.dev/admin/v2"


class SallaError(Exception):
    pass


class SallaConnector(Connector):
    def __init__(self, access_token: str, client: httpx.Client | None = None,
                 allow_advanced: bool = False, base_url: str = API_BASE):
        self.token = access_token
        self.base = (base_url or API_BASE).rstrip("/")
        self._client = client
        self.allow_advanced = allow_advanced

    # ---- plumbing -------------------------------------------------------
    def _headers(self) -> dict:
        return {"Authorization": f"Bearer {self.token}", "Accept": "application/json"}

    def _get(self, path: str, params: dict | None = None) -> httpx.Response:
        if self._client is not None:
            return self._client.get(f"{self.base}{path}", params=params, headers=self._headers())
        with httpx.Client(timeout=TIMEOUT) as c:
            return c.get(f"{self.base}{path}", params=params, headers=self._headers())

    def _put(self, path: str, payload: dict) -> httpx.Response:
        if self._client is not None:
            return self._client.put(f"{self.base}{path}", json=payload, headers=self._headers())
        with httpx.Client(timeout=TIMEOUT) as c:
            return c.put(f"{self.base}{path}", json=payload, headers=self._headers())

    # ---- interface ------------------------------------------------------
    def test_connection(self) -> dict:
        try:
            r = self._get("/products", {"per_page": 1})
        except httpx.HTTPError:
            return {"ok": False, "error": "network"}
        if r.status_code in (401, 403):
            return {"ok": False, "error": "auth"}
        if r.status_code >= 400:
            return {"ok": False, "error": f"http {r.status_code}"}
        data = r.json() if r.content else {}
        total = ((data.get("pagination") or {}).get("total")) if isinstance(data, dict) else None
        return {"ok": True, "products": total}

    def capabilities(self) -> dict:
        return {"fields": ["title", "seo_title", "meta_description", "content"],
                "advanced_fields": ["content"],
                "advanced_enabled": bool(self.allow_advanced),
                "meta_description": "product metadata_description"}

    def list_entities(self, type: str = "products", per_page: int = 20) -> list:
        r = self._get("/products", {"per_page": min(int(per_page or 20), 60)})
        if r.status_code >= 400:
            raise SallaError(f"http {r.status_code}")
        return (r.json() or {}).get("data") or []

    def get_entity(self, entity_id) -> dict:
        r = self._get(f"/products/{entity_id}")
        if r.status_code == 404:
            raise SallaError("product not found")
        if r.status_code >= 400:
            raise SallaError(f"http {r.status_code}")
        d = (r.json() or {}).get("data") or {}
        meta = d.get("metadata") or {}
        return {"id": d.get("id"), "title": d.get("name") or "",
                "content": d.get("description") or "",
                "seo_title": meta.get("title") or "",
                "meta_description": meta.get("description") or ""}

    def update_entity(self, entity_id, fields: dict) -> dict:
        from app.core.changes.fields import is_advanced
        payload: dict = {}
        for field, value in fields.items():
            if is_advanced(field) and not self.allow_advanced:
                raise SallaError(
                    f"advanced field locked: {field} needs the owner to unlock "
                    "advanced fields for this project first")
            if field == "title":
                payload["name"] = value
            elif field == "seo_title":
                payload["metadata_title"] = value
            elif field == "meta_description":
                payload["metadata_description"] = value
            elif field == "content":
                payload["description"] = value
            else:
                raise SallaError(f"field not writable: {field}")
        if not payload:
            return self.get_entity(entity_id)
        r = self._put(f"/products/{entity_id}", payload)
        if r.status_code >= 400:
            raise SallaError(f"http {r.status_code}")
        got = self.get_entity(entity_id)
        for field in ("title", "seo_title", "meta_description", "content"):
            if field in fields and (got.get(field) or "") != fields[field]:
                raise SallaError(f"{field} did not stick on this store")
        return got

    def rollback(self, change_id: int) -> bool:  # pragma: no cover - engine drives this
        raise NotImplementedError("rollback goes through the change engine")

    def export_changes_csv(self) -> str:  # pragma: no cover - engine owns export
        raise NotImplementedError("export goes through the change engine")

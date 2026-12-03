"""WordPress connector: REST API with an application password (no OAuth, no plugin).

Writable fields, and only these:
  title            post/page title (core REST, always writable)
  excerpt          post excerpt (core REST, always writable)
  meta_description SEO meta description, through the SEO plugin that owns it
                   (Yoast `_yoast_wpseo_metadesc` or RankMath `rank_math_description`).
                   WordPress only accepts it when the site has registered the key
                   for REST; when it has not, the write is refused loudly instead
                   of pretending it worked.

The connector never writes on its own: only the change engine calls update_entity,
and only for a change whose status is "approved".
"""
from __future__ import annotations

import httpx

from .base import Connector

TIMEOUT = 25.0
META_KEYS = ("_yoast_wpseo_metadesc", "rank_math_description")
TITLE_META_KEYS = ("_aioseo_title", "_yoast_wpseo_title", "rank_math_title")


class WordPressError(Exception):
    pass


class WordPressConnector(Connector):
    def __init__(self, base_url: str, username: str, app_password: str,
                 client: httpx.Client | None = None,
                 allow_advanced: bool = False):
        self.base = (base_url or "").rstrip("/")
        self.auth = (username, app_password)
        self._client = client
        # slug and content stay locked until the owner unlocks them for this
        # project: a new slug 404s the old URL without a 301, and a content
        # replace rewrites the whole page (Kareem review, 2026-12-04).
        self.allow_advanced = allow_advanced

    # ---- plumbing -------------------------------------------------------
    def _get(self, path: str, params: dict | None = None) -> httpx.Response:
        url = f"{self.base}/wp-json/wp/v2{path}"
        if self._client is not None:
            return self._client.get(url, params=params, auth=self.auth)
        with httpx.Client(timeout=TIMEOUT) as c:
            return c.get(url, params=params, auth=self.auth)

    def _post(self, path: str, payload: dict) -> httpx.Response:
        url = f"{self.base}/wp-json/wp/v2{path}"
        if self._client is not None:
            return self._client.post(url, json=payload, auth=self.auth)
        with httpx.Client(timeout=TIMEOUT) as c:
            return c.post(url, json=payload, auth=self.auth)

    # ---- SEO plugin (the title Google actually shows) -------------------
    def _seo_get(self, path: str, params: dict | None = None) -> httpx.Response:
        url = f"{self.base}/wp-json/aioseo/v1{path}"
        if self._client is not None:
            return self._client.get(url, params=params, auth=self.auth)
        with httpx.Client(timeout=TIMEOUT) as c:
            return c.get(url, params=params, auth=self.auth)

    def _seo_post(self, path: str, payload: dict) -> httpx.Response:
        url = f"{self.base}/wp-json/aioseo/v1{path}"
        if self._client is not None:
            return self._client.post(url, json=payload, auth=self.auth)
        with httpx.Client(timeout=TIMEOUT) as c:
            return c.post(url, json=payload, auth=self.auth)

    def get_seo_title(self, entity_id) -> str:
        """The SEO title stored by the plugin (AIOSEO), or "" when it has none."""
        try:
            r = self._seo_get("/post", {"postId": int(str(entity_id).split("/")[-1])})
            if r.status_code == 200:
                d = r.json().get("data") or {}
                cp = d.get("currentPost") or {}
                return (cp.get("title") or "") if isinstance(cp, dict) else ""
        except Exception:
            pass
        return ""

    def set_seo_title(self, entity_id, value: str) -> dict:
        pid = int(str(entity_id).split("/")[-1])
        before = self.get_seo_title(pid)
        r = self._seo_post("/post", {"id": pid, "title": value})
        if r.status_code >= 400:
            raise WordPressError(f"aioseo http {r.status_code}")
        got = self.get_seo_title(pid)
        if got != value:
            raise WordPressError("the SEO plugin did not keep the new title")
        return {"id": pid, "seo_title": got, "before": before}

    # ---- interface ------------------------------------------------------
    def test_connection(self) -> dict:
        r = self._get("/users/me")
        if r.status_code == 401:
            return {"ok": False, "error": "auth"}
        if r.status_code >= 400:
            return {"ok": False, "error": f"http {r.status_code}"}
        data = r.json() if r.headers.get("content-type", "").startswith("application/json") else {}
        return {"ok": True, "user": data.get("name") or data.get("slug") or ""}

    def capabilities(self) -> dict:
        return {"fields": ["title", "excerpt", "slug", "content", "meta_description", "seo_title"],
                "advanced_fields": ["slug", "content"],
                "advanced_enabled": bool(getattr(self, "allow_advanced", False)),
                "meta_description": "plugin-dependent"}

    def list_entities(self, type: str = "post", per_page: int = 20) -> list:
        path = "/pages" if type == "page" else "/posts"
        r = self._get(path, {"per_page": min(per_page, 100), "context": "edit"})
        if r.status_code >= 400:
            raise WordPressError(f"http {r.status_code}")
        return [{"id": p.get("id"), "title": (p.get("title") or {}).get("raw", "")}
                for p in r.json()]

    def get_entity(self, entity_id) -> dict:
        r = self._get(f"/posts/{entity_id}", {"context": "edit"})
        if r.status_code == 404:
            r = self._get(f"/pages/{entity_id}", {"context": "edit"})
        if r.status_code >= 400:
            raise WordPressError(f"http {r.status_code}")
        d = r.json()
        meta = d.get("meta") or {}
        out = {"id": d.get("id"),
               "title": (d.get("title") or {}).get("raw", ""),
               "excerpt": (d.get("excerpt") or {}).get("raw", ""),
               "slug": d.get("slug") or "",
               "content": (d.get("content") or {}).get("raw", ""),
               "meta_description": "", "seo_title": ""}
        for k in META_KEYS:
            if meta.get(k):
                out["meta_description"] = meta[k]
                break
        for k in TITLE_META_KEYS:
            if meta.get(k):
                out["seo_title"] = meta[k]
                break
        if not out["seo_title"]:
            out["seo_title"] = self.get_seo_title(d.get("id"))
        return out

    def resolve_media(self, image_url: str) -> int | None:
        """Attachment id for an image URL: WordPress media has no URL lookup, so we
        search by file name and confirm the match on the returned source_url."""
        raw = str(image_url or "")
        if "://" not in raw and raw.startswith("name:"):
            raw = raw[5:]          # a long URL we stored by file name
        name = raw.rsplit("/", 1)[-1].split("?")[0]
        stem = name.rsplit(".", 1)[0]
        if not stem:
            return None
        r = self._get("/media", {"search": stem, "per_page": 20})
        if r.status_code >= 400:
            raise WordPressError(f"http {r.status_code}")
        for m in r.json():
            src = (m.get("source_url") or "").split("?")[0]
            if src.rsplit("/", 1)[-1] == name or src == image_url:
                return m.get("id")
        return None

    def update_media_alt(self, image_url: str, alt: str) -> dict:
        mid = self.resolve_media(image_url)
        if not mid:
            raise WordPressError("image not found in the media library")
        r = self._post(f"/media/{mid}", {"alt_text": alt})
        if r.status_code >= 400:
            raise WordPressError(f"http {r.status_code}")
        got = r.json() if r.headers.get("content-type", "").startswith("application/json") else {}
        if (got.get("alt_text") or "") != alt:
            raise WordPressError("the media library did not keep the alt text")
        return {"id": mid, "alt": got.get("alt_text") or ""}

    def update_entity(self, entity_id, fields: dict) -> dict:
        payload: dict = {}
        meta: dict = {}
        from app.core.changes.fields import is_advanced
        for field, value in fields.items():
            if is_advanced(field) and not self.allow_advanced:
                raise WordPressError(
                    f"advanced field locked: {field} needs the owner to unlock "
                    "advanced fields for this project first")
            if field == "title":
                payload["title"] = value
            elif field == "excerpt":
                payload["excerpt"] = value
            elif field == "slug":
                payload["slug"] = value
            elif field == "content":
                payload["content"] = value
            elif field == "alt":
                return self.update_media_alt(str(entity_id), value)
            elif field == "seo_title":
                self.set_seo_title(entity_id, value)
            elif field == "meta_description":
                for k in META_KEYS:
                    meta[k] = value
            else:
                raise WordPressError(f"field not writable: {field}")
        if meta:
            payload["meta"] = meta
        if not payload:  # only SEO-plugin fields: nothing to send to core REST
            return self.get_entity(entity_id)
        r = self._post(f"/posts/{entity_id}", payload)
        if r.status_code == 404:
            r = self._post(f"/pages/{entity_id}", payload)
        if r.status_code >= 400:
            raise WordPressError(f"http {r.status_code}")
        got = self.get_entity(entity_id)
        # WordPress silently drops meta keys it has not registered: say so.
        for field in fields:
            if field == "meta_description" and (got.get("meta_description") or "") != fields[field]:
                raise WordPressError("meta_description is not exposed to REST on this site")
        return got

    def rollback(self, change_id: int) -> bool:  # pragma: no cover - engine drives this
        raise NotImplementedError("rollback goes through the change engine")

    def export_changes_csv(self) -> str:  # pragma: no cover - engine owns export
        raise NotImplementedError("export goes through the change engine")

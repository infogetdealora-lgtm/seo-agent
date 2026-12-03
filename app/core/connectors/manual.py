"""Manual connector: for any platform without a write API.

Nothing is written to the site. The change engine keeps the row and exports a
CSV the client (or a WordPress/Salla admin) applies by hand, so the audit still
produces usable output on platforms we cannot write to yet.
"""
from __future__ import annotations

from .base import Connector


class ManualConnector(Connector):
    writable = False

    def __init__(self, site_url: str = ""):
        self.site_url = site_url

    def test_connection(self) -> dict:
        return {"ok": True, "mode": "manual"}

    def capabilities(self) -> dict:
        return {"fields": [], "mode": "manual"}

    def list_entities(self, type: str) -> list:
        return []

    def get_entity(self, entity_id) -> dict:
        return {}

    def update_entity(self, entity_id, fields: dict) -> dict:
        raise RuntimeError("no write API for this platform: apply from the exported CSV")

    def rollback(self, change_id: int) -> bool:
        return False

    def export_changes_csv(self) -> str:
        return ""

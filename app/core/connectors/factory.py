"""Build the right connector for a project from its stored Connection row.

Credentials live Fernet-encrypted in connections.encrypted_credentials and are
never logged or shown. A project with no write-capable connection gets the
manual connector: the change engine still records and exports the change, it
just cannot apply it, and says so instead of failing silently.
"""
from __future__ import annotations

import json

from app.core.crypto import decrypt_secret

from .manual import ManualConnector
from .wordpress import WordPressConnector


def _credentials(conn) -> dict:
    if not conn or not conn.encrypted_credentials:
        return {}
    try:
        return json.loads(decrypt_secret(conn.encrypted_credentials) or "{}")
    except Exception:
        return {}


def connector_for(db, project) -> object:
    from app.db.models import Connection

    conn = (db.query(Connection)
            .filter_by(project_id=project.id, type="wordpress")
            .order_by(Connection.id.desc()).first())
    if conn:
        creds = _credentials(conn)
        if creds.get("base_url") and creds.get("username") and creds.get("app_password"):
            from app.core.changes.fields import FLAG_KEY
            from app.core.projsettings import get_flag
            return WordPressConnector(creds["base_url"], creds["username"],
                                      creds["app_password"],
                                      allow_advanced=get_flag(db, project.id, FLAG_KEY))
    conn = (db.query(Connection)
            .filter_by(project_id=project.id, type="shopify", status="active")
            .order_by(Connection.id.desc()).first())
    if conn:
        creds = _credentials(conn)
        if creds.get("shop_domain") and creds.get("access_token"):
            from app.core.changes.fields import FLAG_KEY
            from app.core.projsettings import get_flag
            from .shopify import ShopifyConnector
            return ShopifyConnector(creds["shop_domain"], creds["access_token"],
                                    allow_advanced=get_flag(db, project.id, FLAG_KEY))
    conn = (db.query(Connection)
            .filter_by(project_id=project.id, type="salla", status="active")
            .order_by(Connection.id.desc()).first())
    if conn:
        creds = _credentials(conn)
        if creds.get("access_token"):
            from app.core.changes.fields import FLAG_KEY
            from app.core.projsettings import get_flag
            from .salla import SallaConnector
            return SallaConnector(creds["access_token"],
                                  allow_advanced=get_flag(db, project.id, FLAG_KEY))
    conn = (db.query(Connection)
            .filter_by(project_id=project.id, type="zid", status="active")
            .order_by(Connection.id.desc()).first())
    if conn:
        creds = _credentials(conn)
        if creds.get("partner_token") and creds.get("manager_token"):
            from app.core.changes.fields import FLAG_KEY
            from app.core.projsettings import get_flag
            from .zid import ZidConnector
            return ZidConnector(creds["partner_token"], creds["manager_token"],
                                allow_advanced=get_flag(db, project.id, FLAG_KEY))
    return ManualConnector(getattr(project, "base_url", "") or "")

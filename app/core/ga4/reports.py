"""Read GA4 numbers with the grant that was stored at connect time.

Connect-only until now: the OAuth token was saved and nothing read it, so the
connections screen could only say "ready". This module turns the same
read-only grant into the numbers an owner actually asks for — sessions, users,
page views and the top pages for the last N days — through the Analytics Data
API, and lists the properties the grant can see through the Admin API
(Ahmed, 2026-12-08).

Nothing here writes to the user's Analytics account: every call is a read.
"""
from __future__ import annotations

import datetime as dt
import json

import httpx

from app.core.crypto import encrypt_secret

from . import google

ADMIN_URL = "https://analyticsadmin.googleapis.com/v1beta/accountSummaries"
DATA_URL = "https://analyticsdata.googleapis.com/v1beta/properties/{pid}:runReport"

# Google's own labels for the two numbers an owner reads first.
METRICS = ("sessions", "totalUsers", "screenPageViews")


class Ga4Error(Exception):
    """A read that could not be completed. `code` is shown, never a stack."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def _http(client=None):
    return client if client is not None else httpx.Client(timeout=30)


def _get(client, url: str, token: str) -> dict:
    r = client.get(url, headers={"Authorization": f"Bearer {token}"})
    r.raise_for_status()
    return r.json()


def _post(client, url: str, token: str, body: dict) -> dict:
    r = client.post(url, headers={"Authorization": f"Bearer {token}"}, json=body)
    r.raise_for_status()
    return r.json()


def access_token(creds: dict, client=None) -> str:
    """The stored access token while it is live, else a refreshed one."""
    token = (creds.get("access_token") or "").strip()
    expires_at = creds.get("expires_at") or ""
    if token and expires_at:
        try:
            fresh = (dt.datetime.fromisoformat(expires_at) - dt.timedelta(seconds=60)
                     > dt.datetime.now(dt.timezone.utc))
        except (TypeError, ValueError):
            fresh = False
        if fresh:
            return token
    refresh = (creds.get("refresh_token") or "").strip()
    if not refresh:
        raise Ga4Error("no_refresh_token")
    try:
        payload = google.refresh_access_token(refresh)
    except Exception:  # noqa: BLE001 - network and Google refusals are the same to us
        raise Ga4Error("refresh_failed") from None
    token = (payload.get("access_token") or "").strip()
    if not token:
        raise Ga4Error("refresh_failed")
    return token


def list_properties(creds: dict, client=None) -> list:
    """Every property the grant can read: [{property, name, account}]."""
    token = access_token(creds, client)
    try:
        payload = _get(_http(client), ADMIN_URL, token)
    except Exception:  # noqa: BLE001
        raise Ga4Error("admin_failed") from None
    out = []
    for account in payload.get("accountSummaries") or []:
        account_name = account.get("displayName") or ""
        for prop in account.get("propertySummaries") or []:
            prop_id = prop.get("property") or ""
            if not prop_id:
                continue
            out.append({"property": prop_id,
                        "name": prop.get("displayName") or prop_id,
                        "account": account_name})
    return out


def _number(value) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return 0.0


def overview(creds: dict, property_id: str, days: int = 28, client=None) -> dict:
    """Totals for the window: sessions, users, page views."""
    token = access_token(creds, client)
    body = {
        "dateRanges": [{"startDate": f"{int(days)}daysAgo", "endDate": "today"}],
        "metrics": [{"name": m} for m in METRICS],
    }
    try:
        payload = _post(_http(client), DATA_URL.format(pid=property_id), token, body)
    except Exception:  # noqa: BLE001
        raise Ga4Error("report_failed") from None
    rows = payload.get("rows") or []
    if not rows:
        return {"sessions": 0, "users": 0, "views": 0, "days": int(days)}
    values = rows[0].get("metricValues") or []
    return {
        "sessions": int(_number(values[0].get("value")) if len(values) > 0 else 0),
        "users": int(_number(values[1].get("value")) if len(values) > 1 else 0),
        "views": int(_number(values[2].get("value")) if len(values) > 2 else 0),
        "days": int(days),
    }


def top_pages(creds: dict, property_id: str, days: int = 28, limit: int = 10,
              client=None) -> list:
    """The pages with the most views in the window: [{path, views}]."""
    token = access_token(creds, client)
    body = {
        "dateRanges": [{"startDate": f"{int(days)}daysAgo", "endDate": "today"}],
        "dimensions": [{"name": "pagePath"}],
        "metrics": [{"name": "screenPageViews"}],
        "orderBys": [{"metric": {"metricName": "screenPageViews"}, "desc": True}],
        "limit": max(1, min(50, int(limit))),
    }
    try:
        payload = _post(_http(client), DATA_URL.format(pid=property_id), token, body)
    except Exception:  # noqa: BLE001
        raise Ga4Error("report_failed") from None
    out = []
    for row in payload.get("rows") or []:
        dims = row.get("dimensionValues") or []
        metrics = row.get("metricValues") or []
        path = (dims[0].get("value") if dims else "") or ""
        views = int(_number(metrics[0].get("value") if metrics else 0))
        out.append({"path": path, "views": views})
    return out


def with_property(creds: dict, property_id: str) -> str:
    """The same grant with a chosen property, re-encrypted for storage."""
    updated = dict(creds)
    updated["property"] = property_id
    return encrypt_secret(json.dumps(updated))

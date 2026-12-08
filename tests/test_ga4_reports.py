"""GA4 report reads: the token path, the property list and the two reports.

No network: a fake httpx client stands in for Google and records what was
asked, so a wrong URL, a wrong metric or a missing orderBy fails here instead
of on a customer's account.
"""
import datetime as dt

import pytest

from app.core.ga4 import google as ga4_google
from app.core.ga4 import reports as ga4_reports


class FakeResponse:
    def __init__(self, payload):
        self._payload = payload

    def raise_for_status(self):
        return None

    def json(self):
        return self._payload


class FakeClient:
    def __init__(self, get_payload=None, post_payload=None):
        self.get_payload = get_payload or {}
        self.post_payload = post_payload or {}
        self.calls = []

    def get(self, url, headers=None):
        self.calls.append(("get", url, None))
        return FakeResponse(self.get_payload)

    def post(self, url, headers=None, json=None):
        self.calls.append(("post", url, json))
        return FakeResponse(self.post_payload)


def _future():
    return (dt.datetime.now(dt.timezone.utc) + dt.timedelta(hours=1)).isoformat()


def _past():
    return (dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=1)).isoformat()


def test_access_token_reuses_a_live_token():
    client = FakeClient()
    creds = {"access_token": "live", "expires_at": _future(), "refresh_token": "r"}
    assert ga4_reports.access_token(creds, client) == "live"
    assert client.calls == []


def test_access_token_refreshes_an_expired_one(monkeypatch):
    seen = {}

    def fake_refresh(refresh_token):
        seen["rt"] = refresh_token
        return {"access_token": "fresh"}

    monkeypatch.setattr(ga4_google, "refresh_access_token", fake_refresh)
    creds = {"access_token": "old", "expires_at": _past(), "refresh_token": "r1"}
    assert ga4_reports.access_token(creds, FakeClient()) == "fresh"
    assert seen["rt"] == "r1"


def test_access_token_without_refresh_token_raises():
    with pytest.raises(ga4_reports.Ga4Error) as exc:
        ga4_reports.access_token({"access_token": "old", "expires_at": _past()}, FakeClient())
    assert exc.value.code == "no_refresh_token"


def test_list_properties_flattens_accounts():
    payload = {"accountSummaries": [
        {"displayName": "Couponatkom", "propertySummaries": [
            {"property": "properties/111", "displayName": "Main"},
            {"property": "properties/222", "displayName": "Blog"},
        ]},
        {"displayName": "Other", "propertySummaries": [
            {"property": "properties/333", "displayName": "Shop"},
        ]},
    ]}
    client = FakeClient(get_payload=payload)
    props = ga4_reports.list_properties({"access_token": "t", "expires_at": _future()}, client)
    assert [p["property"] for p in props] == ["properties/111", "properties/222", "properties/333"]
    assert props[0] == {"property": "properties/111", "name": "Main", "account": "Couponatkom"}
    assert client.calls[0][1] == ga4_reports.ADMIN_URL


def test_overview_reads_the_three_metrics():
    payload = {"rows": [{"metricValues": [{"value": "1200"}, {"value": "900"}, {"value": "3400"}]}]}
    client = FakeClient(post_payload=payload)
    got = ga4_reports.overview({"access_token": "t", "expires_at": _future()}, "properties/1",
                               days=28, client=client)
    assert got == {"sessions": 1200, "users": 900, "views": 3400, "days": 28}
    method, url, body = client.calls[0]
    assert url.endswith("properties/1:runReport")
    assert [m["name"] for m in body["metrics"]] == ["sessions", "totalUsers", "screenPageViews"]
    assert body["dateRanges"][0]["startDate"] == "28daysAgo"


def test_overview_with_no_rows_is_zeroes():
    client = FakeClient(post_payload={"rows": []})
    got = ga4_reports.overview({"access_token": "t", "expires_at": _future()}, "properties/1",
                               client=client)
    assert got["sessions"] == 0 and got["users"] == 0 and got["views"] == 0


def test_top_pages_asks_for_descending_views_and_keeps_the_order():
    payload = {"rows": [
        {"dimensionValues": [{"value": "/"}], "metricValues": [{"value": "800"}]},
        {"dimensionValues": [{"value": "/blog"}], "metricValues": [{"value": "120"}]},
    ]}
    client = FakeClient(post_payload=payload)
    pages = ga4_reports.top_pages({"access_token": "t", "expires_at": _future()},
                                  "properties/9", days=28, limit=10, client=client)
    assert pages == [{"path": "/", "views": 800}, {"path": "/blog", "views": 120}]
    body = client.calls[0][2]
    assert body["dimensions"][0]["name"] == "pagePath"
    assert body["orderBys"][0]["metric"]["metricName"] == "screenPageViews"
    assert body["orderBys"][0]["desc"] is True
    assert body["limit"] == 10


def test_a_google_failure_becomes_a_code_not_a_traceback():
    class Boom(FakeClient):
        def post(self, url, headers=None, json=None):
            raise RuntimeError("google said no")

    with pytest.raises(ga4_reports.Ga4Error) as exc:
        ga4_reports.overview({"access_token": "t", "expires_at": _future()}, "properties/1",
                             client=Boom())
    assert exc.value.code == "report_failed"


def test_with_property_round_trips_through_the_encrypted_blob():
    creds = {"refresh_token": "r", "access_token": "t", "expires_at": _future(),
             "email": "a@b.c", "scopes": ga4_reports.google.SCOPE}
    blob = ga4_reports.with_property(creds, "properties/777")
    back = ga4_google.read_creds(blob)
    assert back["property"] == "properties/777"
    assert back["refresh_token"] == "r"

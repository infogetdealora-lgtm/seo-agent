"""Kareem's probe fixture: routes serve the controlled link scenarios and the
dead targets really 404. Keeps the live-verification matrix honest."""
import re

from fastapi.testclient import TestClient

from app.main import app

client = TestClient(app)

EN = "/en/probe-fixture"
EN_NOHL = "/en/probe-fixture/no-hreflang"
AR_NOON = "/ar/probe-fixture/كوبونات-نون"
AR_NAMSHI = "/ar/probe-fixture/كوبونات-نمشي"
AR_NAMSHI_BAD = "/ar/probe-fixture/خصم-نمشي"
AR_DEAD = "/ar/probe-fixture/عرض-منتهي"
EN_DEAD = "/en/probe-fixture/missing-en"


def _links(html, href):
    return len(re.findall(r'href="' + re.escape(href) + r'"', html))


def test_en_index_200_with_hreflang_and_links():
    r = client.get(EN)
    assert r.status_code == 200
    assert r.headers["x-robots-tag"] == "noindex, nofollow"
    assert 'hreflang="ar" href="' + AR_NOON + '"' in r.text
    assert _links(r.text, AR_NOON) >= 2            # hreflang + body link
    assert _links(r.text, AR_NAMSHI_BAD) >= 1      # wrong-slug link
    assert _links(r.text, AR_DEAD) >= 1            # dead Arabic link
    assert _links(r.text, EN_NOHL) >= 1


def test_en_no_hreflang_page_200():
    r = client.get(EN_NOHL)
    assert r.status_code == 200
    assert 'hreflang="ar"' not in r.text
    assert _links(r.text, AR_NAMSHI) >= 1          # correct vs canonical
    assert _links(r.text, AR_NAMSHI_BAD) >= 1      # mismatch vs canonical
    assert _links(r.text, EN_DEAD) >= 1            # dead EN link (check B)
    assert _links(r.text, AR_NOON + "/") >= 1      # 301 branch


def test_arabic_pages_canonicals():
    r = client.get(AR_NOON)
    assert r.status_code == 200
    assert '<link rel="canonical" href="' + AR_NOON + '">' in r.text
    assert 'hreflang="en" href="' + EN + '"' in r.text

    r = client.get(AR_NAMSHI)
    assert r.status_code == 200
    assert '<link rel="canonical" href="' + AR_NAMSHI + '">' in r.text


def test_bad_slug_page_200_with_different_canonical():
    r = client.get(AR_NAMSHI_BAD)
    assert r.status_code == 200
    assert '<link rel="canonical" href="' + AR_NAMSHI + '">' in r.text


def test_dead_targets_404():
    assert client.get(AR_DEAD).status_code == 404
    assert client.get(EN_DEAD).status_code == 404


def test_trailing_slash_301_branch():
    from urllib.parse import unquote
    r = client.get(AR_NOON + "/", follow_redirects=False)
    assert r.status_code == 301
    assert unquote(r.headers["location"]).endswith(AR_NOON)


def test_fixture_not_in_app_ui():
    # the fixture must stay unlinked from the real UI
    r = client.get("/")
    assert r.status_code == 200
    assert "probe-fixture" not in r.text

from types import SimpleNamespace as NS

from app.core import site_tags as st


def test_empty_renders_nothing():
    s = NS(site_ga4_id="", site_gtm_id="")
    assert str(st.head_snippet(s)) == "" and str(st.body_snippet(s)) == ""


def test_invalid_ids_render_nothing():
    s = NS(site_ga4_id="UA-123", site_gtm_id="<script>")
    assert str(st.head_snippet(s)) == "" and str(st.body_snippet(s)) == ""


def test_ga4_only():
    h = str(st.head_snippet(NS(site_ga4_id=" g-ab12cd34 ", site_gtm_id="")))
    assert "gtag/js?id=G-AB12CD34" in h and "gtm.js" not in h


def test_gtm_wins_over_ga4():
    s = NS(site_ga4_id="G-AB12CD34", site_gtm_id="gtm-abc123")
    h = str(st.head_snippet(s))
    assert "GTM-ABC123" in h and "gtag/js" not in h
    assert "ns.html?id=GTM-ABC123" in str(st.body_snippet(s))


def test_pages_render_without_ids(client=None):
    from fastapi.testclient import TestClient
    from app.main import app
    r = TestClient(app).get("/landing")
    assert r.status_code == 200 and "googletagmanager" not in r.text


def test_ga4_waits_for_the_load_event():
    h = str(st.head_snippet(NS(site_ga4_id="G-AB12CD34", site_gtm_id="")))
    assert st.GA4_AFTER_LOAD is True
    # nothing is fetched while the page is still painting
    assert "<script async src=" not in h
    assert "addEventListener('load',go)" in h
    # and the pageview is still queued, so gtag.js replays it when it arrives
    assert "gtag('config','G-AB12CD34')" in h
    assert "gtag/js?id=G-AB12CD34" in h


def test_the_flag_puts_the_tag_back_in_the_head():
    s = NS(site_ga4_id="G-AB12CD34", site_gtm_id="")
    old = st.GA4_AFTER_LOAD
    try:
        st.GA4_AFTER_LOAD = False
        h = str(st.head_snippet(s))
        assert '<script async src="https://www.googletagmanager.com/gtag/js?id=G-AB12CD34">' in h
    finally:
        st.GA4_AFTER_LOAD = old

"""The dashboard says when a scan stopped at the page cap.

A 40-page scan of a 1000-page site printed "40 صفحة مفحوصة" with nothing to say
it had not seen the rest (parent, 8 December).
"""
import os


class _Run:
    def __init__(self, pages):
        self.pages_count = pages


def test_a_scan_that_reached_the_cap_is_partial(monkeypatch):
    from app.web import routes_gsc

    monkeypatch.setattr("app.core.crawler.cap.crawl_cap", lambda *a, **k: 40)
    cap, partial = routes_gsc._crawl_partial(None, None, None, _Run(40))
    assert (cap, partial) == (40, True)


def test_a_scan_that_finished_the_site_is_not_partial(monkeypatch):
    from app.web import routes_gsc

    monkeypatch.setattr("app.core.crawler.cap.crawl_cap", lambda *a, **k: 1000)
    cap, partial = routes_gsc._crawl_partial(None, None, None, _Run(37))
    assert (cap, partial) == (1000, False)


def test_the_note_exists_in_both_languages_and_the_page_prints_it():
    import json
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    ar = json.load(open(os.path.join(root, "app", "locales", "ar.json"), encoding="utf-8"))
    en = json.load(open(os.path.join(root, "app", "locales", "en.json"), encoding="utf-8"))
    assert ar["dash.partial_crawl"].strip() and en["dash.partial_crawl"].strip()
    assert set(ar) == set(en)
    page = open(os.path.join(root, "app", "web", "templates", "dashboard.html"), encoding="utf-8").read()
    assert "dash.partial_crawl" in page

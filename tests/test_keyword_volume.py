"""Search volume from Bing Keyword Research, and every number names its source.

Rules (parent, 2026-12-06): every number on screen carries its source; a term
with no data says «غير متاح» — never a zero, never an estimate.
"""
import os

os.environ.setdefault("DATABASE_URL", "sqlite:////tmp/keyword_volume_test.db")
os.environ.setdefault("SECRET_KEY", "test-secret-key")

import datetime as dt
import json
import re
from pathlib import Path

import pytest

from app.core.connectors import bing

ROOT = Path(__file__).resolve().parent.parent
TPL = (ROOT / "app" / "web" / "templates" / "dashboard.html").read_text(encoding="utf-8")

# The documented payload shape (learn.microsoft.com IWebmasterApi.GetKeywordStats).
PAYLOAD = {"d": [
    {"__type": "KeywordStats", "BroadImpressions": 1397, "Date": "/Date(1720854000000)/",
     "Impressions": 597, "Query": "dog beds"},
    {"__type": "KeywordStats", "BroadImpressions": 2133, "Date": "/Date(1734768000000)/",
     "Impressions": 941, "Query": "dog beds"},
    {"__type": "KeywordStats", "BroadImpressions": 1853, "Date": "/Date(1735372800000)/",
     "Impressions": 734, "Query": "dog beds"},
]}


def test_parser_reads_the_weekly_series_newest_first():
    rows = bing.parse_keyword_stats(PAYLOAD)
    assert [r["impressions"] for r in rows] == [734, 941, 597]
    assert rows[0]["broad"] == 1853
    assert rows[0]["query"] == "dog beds"
    assert all(isinstance(r["week"], dt.datetime) for r in rows)


def test_latest_volume_is_the_newest_week_and_none_when_empty():
    vol = bing.latest_volume(bing.parse_keyword_stats(PAYLOAD))
    assert vol["impressions"] == 734 and vol["source"] == "Bing"
    assert bing.latest_volume([]) is None


def test_the_request_never_sends_a_language_parameter(monkeypatch):
    seen = {}

    class R:
        status_code = 200

        def raise_for_status(self):
            pass

        def json(self):
            return PAYLOAD

    def fake_get(url, params=None, timeout=None):
        seen["url"], seen["params"] = url, params
        return R()

    monkeypatch.setattr(bing.httpx, "get", fake_get)
    rows = bing.fetch_keyword_stats("KEY", "dog beds", "be")
    assert seen["url"].endswith("/GetKeywordStats")
    # Bing answers every language value with HTTP 400 ErrorCode 8 (measured
    # 2026-12-07), so the call must not carry one at all.
    assert seen["params"] == {"apikey": "KEY", "q": "dog beds", "country": "be"}
    assert "language" not in seen["params"]
    assert len(rows) == 3


def test_the_headline_volume_is_the_broad_impressions():
    # Arabic terms report strict 0 in every week (measured on «كود خصم», eg);
    # the broad number is the real demand figure and is what the page shows.
    rows = bing.parse_keyword_stats({"d": [
        {"BroadImpressions": 40, "Date": "/Date(1796342400000)/",
         "Impressions": 0, "Query": "\u0643\u0648\u062f \u062e\u0635\u0645"}]})
    vol = bing.latest_volume(rows)
    assert vol["volume"] == 40 and vol["impressions"] == 0


def test_strict_is_the_fallback_when_broad_is_missing():
    rows = bing.parse_keyword_stats({"d": [
        {"BroadImpressions": 0, "Date": "/Date(1796342400000)/",
         "Impressions": 7, "Query": "coupon"}]})
    assert bing.latest_volume(rows)["volume"] == 7


def test_the_volume_column_says_not_available_instead_of_zero():
    assert "dash.col.volume" in TPL
    assert "src.na" in TPL and "src.bing" in TPL
    assert "volumes.get(q.query)" in TPL


def test_the_four_old_columns_name_their_source_too():
    # The GSC numbers had no source line on live; this is the regression test.
    assert 'class="src-line"' in TPL and "dash.src.gsc" in TPL
    assert TPL.index('class="src-line"') > TPL.index("top_queries")


@pytest.mark.parametrize("lang", ["ar", "en"])
def test_the_new_labels_exist_in_both_languages(lang):
    data = json.loads((ROOT / "app" / "locales" / f"{lang}.json").read_text(encoding="utf-8"))
    for key in ("dash.col.volume", "dash.src.gsc", "src.bing", "src.na"):
        assert data.get(key), key


def test_the_migration_has_a_rollback():
    mig = (ROOT / "migrations" / "versions" / "0005_keyword_volume.py").read_text(encoding="utf-8")
    assert "def upgrade()" in mig and "def downgrade()" in mig
    assert "drop_table" in mig


def _render_table(queries, volumes):
    """Render the real query table block from dashboard.html."""
    from jinja2 import Environment
    block = re.search(r"<table>.*?</table>", TPL, re.S).group(0)
    env = Environment()
    env.filters["round"] = round
    return env.from_string(block).render(
        t=lambda k: k, top_queries=queries, volumes=volumes)


def test_the_volume_cell_says_not_available_instead_of_a_number():
    q = type("Q", (), {"query": "قضية", "impressions": 40, "clicks": 2, "pos": 6.0})()
    out = _render_table([q], {})
    assert "src.na" in out            # words, not a zero
    assert "src.bing" not in out


def test_a_cached_volume_prints_the_number_with_its_source_and_week():
    q = type("Q", (), {"query": "قضية", "impressions": 40, "clicks": 2, "pos": 6.0})()
    v = type("V", (), {"impressions": 734, "week": dt.datetime(2026, 12, 2)})()
    out = _render_table([q], {"قضية": v})
    assert "734" in out and "src.bing" in out and "02/12/2026" in out


def test_the_source_line_sits_directly_under_the_table():
    assert re.search(r"</table>\s*</div>\s*<p class=\"src-line\">\{\{ t\('dash\.src\.gsc'\) \}\}",
                     TPL), "the GSC source line must follow the table it belongs to"

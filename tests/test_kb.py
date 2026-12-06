"""Knowledge-base retrieval: the tokeniser, BM25 ranking, and the endpoint.

No network, no database: the corpus ships in docs/knowledge-base/rules.json.
"""
from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.core.kb import store  # noqa: E402
from app.core.kb.tokenize import normalize, tokenize  # noqa: E402


def ids(results):
    return [r["id"] for r in results]


def test_normalize_unifies_arabic_letter_shapes():
    assert normalize("قاعدة") == normalize("قاعده")
    assert normalize("إستخدام") == normalize("استخدام")
    assert normalize("أكواد") == normalize("اكواد")
    assert normalize("مُحَسَّن") == "محسن"          # tashkeel dropped


def test_tokenize_drops_stopwords_and_short_tokens():
    tokens = tokenize("ما هي القاعدة التي في الموقع؟")
    assert "القاعده" in tokens
    assert "ما" not in tokens and "هي" not in tokens and "في" not in tokens


def test_every_hit_carries_a_source_and_a_quote():
    for hit in store.ask("structured data", k=10):
        assert hit["source_url"].startswith("http")
        assert hit["quote"].strip()
        assert hit["confidence"] in ("official", "peer_reviewed", "patent", "proposal")


def test_googlebot_question_lands_on_the_googlebot_rule():
    assert ids(store.ask("Googlebot blocked in robots.txt", k=3))[0] == "R02"


def test_arabic_question_finds_the_same_rule():
    assert "R02" in ids(store.ask("حجب جوجل في robots", k=3))


def test_llms_question_lands_on_the_llms_rules():
    top = set(ids(store.ask("llms.txt", k=3)))
    assert top & {"R34", "R36"}


def test_core_web_vitals_question_lands_on_the_cwv_rules():
    top = set(ids(store.ask("Core Web Vitals LCP slow page", k=3)))
    assert top & {"R27", "R28"}


def test_an_empty_or_stopword_query_returns_nothing():
    assert store.ask("") == []
    assert store.ask("   ") == []
    assert store.ask("من في على") == []


def test_k_and_layer_are_respected():
    assert len(store.ask("schema", k=2)) <= 2
    hits = store.ask("schema", k=10, layer="structured")
    assert hits and all(h["layer"] == "structured" for h in hits)


def test_stats_match_the_corpus():
    st = store.stats()
    rules = store.index()["rules"]
    assert st["rules"] == len(rules) >= 46
    assert sum(st["by_status"].values()) == st["rules"]


def test_endpoint_refuses_anonymous_callers():
    from starlette.testclient import TestClient
    from app.main import app

    r = TestClient(app).post("/kb/ask", json={"query": "robots"})
    assert r.status_code == 401


def test_endpoint_answers_a_signed_in_question(monkeypatch):
    from starlette.testclient import TestClient
    from app.main import app
    from app.web import routes_kb

    monkeypatch.setattr(routes_kb.auth, "current_user", lambda request: {"id": 1})
    client = TestClient(app)

    r = client.post("/kb/ask", json={"query": "Core Web Vitals", "k": 3})
    assert r.status_code == 200
    data = r.json()
    assert data["count"] >= 1
    assert data["results"][0]["source_url"].startswith("http")
    assert data["results"][0]["quote"]

    assert client.post("/kb/ask", json={"query": ""}).status_code == 400
    assert client.post("/kb/ask", json={"query": "robots", "k": 999}).json()["count"] <= 50
    assert client.get("/kb/stats").json()["rules"] >= 146


def test_a_plain_arabic_complaint_reaches_the_metric_rule():
    # «بطيء» appears in no rule: the rule speaks in metric names. The query
    # expansion carries the intent across, and only for the query.
    assert ids(store.ask("الموقع بطيء", k=1)) == ["R27"]
    assert ids(store.ask("سرعة الصفحة ضعيفة", k=1)) == ["R27"]


def test_site_name_question_lands_on_the_site_name_rule():
    # Batch 2 added the WebSite/site-name rules; «أسماء» is not how the rule
    # spells it, so the expansion has to carry the query across.
    hits = ids(store.ask("بيانات منظمة لأسماء المواقع", k=5))
    assert "R79" in hits


def test_definite_article_does_not_hide_the_word():
    # «التباين» in a question, «تباين» in the rule: the prefix is not a
    # different word, and a user who types it must still reach the rule.
    assert "تباين" in tokenize("التباين")
    assert "R110" in ids(store.ask("التباين في الألوان", k=5))


def test_a_recommendation_needs_a_check_that_actually_failed():
    # title_missing failed: the title rules come back, and nothing else does.
    gated = store.ask("عنوان الصفحة", k=10, failed_checks={"title_missing"})
    assert gated, "the gate must not empty a query that has a failed check"
    for hit in gated:
        assert "title_missing" in (hit.get("app_checks") or []), hit["id"]

    # A check that no rule measures, or none at all: nothing comes back.
    assert store.ask("عنوان الصفحة", k=10, failed_checks={"no_such_check"}) == []

    # A rule with no check attached never passes the gate.
    untested = [r["id"] for r in store.rules_for_failures({"title_missing"})]
    assert all(store.rule(rid)["app_checks"] for rid in untested)


def test_rules_for_failures_reports_which_check_matched():
    rules = store.rules_for_failures(["title_missing", "cwv_lcp_slow"])
    assert rules
    matched = {c for r in rules for c in r["matched_checks"]}
    assert matched <= {"title_missing", "cwv_lcp_slow"}
    assert "cwv_lcp_slow" in matched
    assert store.rules_for_failures([]) == []


def test_recommendations_endpoint_requires_failed_checks(monkeypatch):
    from fastapi.testclient import TestClient
    from app.main import app
    from app.web import routes_kb
    monkeypatch.setattr(routes_kb.auth, "current_user", lambda request: {"id": 1})
    client = TestClient(app)

    assert client.post("/kb/recommendations", json={}).status_code == 400
    assert client.post("/kb/recommendations",
                       json={"failed_checks": []}).status_code == 400

    r = client.post("/kb/recommendations",
                    json={"failed_checks": ["title_missing"]})
    assert r.status_code == 200
    data = r.json()
    assert data["count"] >= 1
    assert all("title_missing" in rule["app_checks"] for rule in data["rules"])
    assert data["rules"][0]["quote"] and data["rules"][0]["source_url"]

    gated = client.post("/kb/ask", json={"query": "عنوان", "k": 5,
                                         "failed_checks": ["title_missing"]}).json()
    assert gated["gated"] is True
    assert all("title_missing" in hit["app_checks"] for hit in gated["results"])

"""The ranked fix plan: order, evidence, caps, and both languages on screen."""
from app.core.aeo import fixes as F
from app.web.routes_aeo import COPY, _html


def _base_data():
    return {
        "project": {"id": 23, "name": "كوبوناتكم", "base_url": "https://couponatkom.com"},
        "access": {"bots": [{"agent": "GPTBot", "operator": "OpenAI", "why": "",
                             "kind": "ai", "state": "blocked", "explicit": True,
                             "blocked_paths": ["/"]}],
                   "llms": {"present": False, "url": "https://couponatkom.com/llms.txt",
                            "bytes": 0}},
        "result": {"score": 42, "grade": "weak",
                   "categories": [{"label": "الوصول", "score": 40, "weight": 50}],
                   "issues": [{"check_id": "c1", "severity": "high",
                               "title": "عنوان ناقص", "fix": "اكتب عنوان",
                               "category": "x"}]},
        "visibility": {"available": True, "answers": 10, "mention_rate": 40,
                       "citation_rate": 10, "recommendation_rate": 10,
                       "avg_position": 3, "share_of_voice": 12,
                       "fixes": [{"kind": "not_mentioned", "qid": "q1",
                                  "question": "أفضل كوبونات"},
                                 {"kind": "not_cited", "qid": "q2",
                                  "question": "كوبون خصم"}],
                       "evidence": []},
        "accuracy": {"available": True, "claims": 3, "matched": 2, "accuracy": 0.667,
                     "unmatched": [{"claim": "9999 ريال", "answer_id": 2}]},
    }


def test_wrong_claim_outranks_everything_and_keeps_its_answer_id():
    data = _base_data()
    plan = F.rank(site=data["result"], access=data["access"],
                  visibility=data["visibility"], accuracy=data["accuracy"])
    assert plan[0]["kind"] == "wrong_claim"
    assert plan[0]["rank"] == 1
    assert plan[0]["evidence"] == [{"type": "claim", "ref": "2", "text": "9999 ريال"}]


def test_every_fix_carries_evidence_and_both_languages():
    data = _base_data()
    plan = F.rank(site=data["result"], access=data["access"],
                  visibility=data["visibility"], accuracy=data["accuracy"])
    assert len(plan) >= 5
    for f in plan:
        assert f["evidence"] and f["evidence"][0]["ref"] != ""
        assert f["title"]["ar"] and f["title"]["en"]
        assert f["action"]["ar"] and f["action"]["en"]


def test_missing_measurements_produce_no_invented_fix():
    plan = F.rank(site={"issues": []}, access={"bots": [], "llms": {"present": True}},
                  visibility={"available": False}, accuracy={"available": False})
    assert plan == []


def test_per_kind_cap_keeps_the_plan_readable():
    questions = [{"kind": "not_mentioned", "qid": f"q{i}", "question": f"سؤال {i}"}
                 for i in range(30)]
    plan = F.rank(visibility={"fixes": questions}, access={}, site={"issues": []})
    assert len(plan) == F.PER_KIND
    assert [f["rank"] for f in plan] == list(range(1, F.PER_KIND + 1))


def test_for_ui_counts_by_kind():
    data = _base_data()
    got = F.for_ui(site=data["result"], access=data["access"],
                   visibility=data["visibility"], accuracy=data["accuracy"])
    assert got["count"] == len(got["items"])
    assert sum(got["counts"].values()) == got["count"]
    assert got["counts"]["wrong_claim"] == 1


def test_screen_shows_the_plan_in_arabic_and_english():
    data = _base_data()
    data["plan"] = F.for_ui(site=data["result"], access=data["access"],
                            visibility=data["visibility"],
                            accuracy=data["accuracy"])
    ar = _html(data, COPY["ar"], "ar")
    en = _html(data, COPY["en"], "en")
    assert "خطة الإصلاح المرتبة" in ar and "9999 ريال" in ar
    assert "Ranked fix plan" in en and "9999" in en
    assert 'dir="rtl"' in ar and 'dir="ltr"' in en


def test_screen_says_no_open_fixes_instead_of_an_empty_list():
    data = _base_data()
    data["visibility"] = {"available": False}
    data["accuracy"] = {"available": False}
    data["access"] = {"bots": [], "llms": {"present": True, "bytes": 120}}
    data["result"] = {"score": 90, "grade": "strong", "categories": [], "issues": []}
    data["plan"] = F.for_ui(site=data["result"], access=data["access"],
                            visibility=data["visibility"], accuracy=data["accuracy"])
    assert "مفيش بنود إصلاح مفتوحة" in _html(data, COPY["ar"], "ar")

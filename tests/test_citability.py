from types import SimpleNamespace
from app.core.audit.base import Ctx, REGISTRY
from app.core.audit import checks  # noqa: F401  (registers)


def page(id=1, url="https://x.test/a", words=800, extras=None, status=200):
    return SimpleNamespace(id=id, url=url, word_count=words, extras=extras,
                           status_code=status)


def ctx_of(pages):
    return Ctx(pages=pages, all_pages=pages, base_url="https://x.test",
               settings=None)


GOOD = {"first_paragraph": "إجابة مباشرة وواضحة على سؤال القارئ في سطور قليلة " * 3,
        "first_paragraph_words": 40, "headings": ["إزاي تعمل كده؟", "ليه مهم؟"],
        "question_headings": 2, "para_count": 8, "long_paras": 0,
        "has_blockquote": True, "has_stats": True, "has_year": True,
        "has_update_date": True}
BAD = {"first_paragraph": "أهلا", "first_paragraph_words": 3,
       "headings": ["مقدمة", "تفاصيل"], "question_headings": 0,
       "para_count": 9, "long_paras": 4,
       "has_blockquote": False, "has_stats": False, "has_year": False,
       "has_update_date": False}


def issues_for(check_id, ctx):
    return REGISTRY[check_id].issues(ctx)


def test_clean_page_passes():
    c = ctx_of([page(extras=GOOD)])
    for cid in ["cit_no_direct_answer", "cit_no_question_headings",
                "cit_long_paragraphs", "cit_no_evidence", "cit_no_update_date"]:
        assert issues_for(cid, c) == []


def test_bad_page_flags_all():
    c = ctx_of([page(extras=BAD)])
    for cid in ["cit_no_direct_answer", "cit_no_question_headings",
                "cit_long_paragraphs", "cit_no_evidence", "cit_no_update_date"]:
        out = issues_for(cid, c)
        assert len(out) == 1, cid
        assert out[0]["details"]["url"] == "https://x.test/a"


def test_thin_and_legacy_pages_skipped():
    c = ctx_of([page(id=1, words=100, extras=BAD),   # too thin
                page(id=2, url="https://x.test/b", extras=None)])  # pre-feature crawl
    for cid in ["cit_no_direct_answer", "cit_no_evidence"]:
        assert issues_for(cid, c) == []


def test_single_question_heading_counts():
    ex = dict(GOOD)
    ex["question_headings"] = 1
    c = ctx_of([page(extras=ex)])
    assert issues_for("cit_no_question_headings", c) == []

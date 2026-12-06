"""Keyword expansion from our own GSC queries (item 83).

Every number in an idea has to be explainable: `score` is the sum of the
impressions of the queries the phrase came from, and `support` is how many
distinct queries used it. Both are recomputed by hand in the tests below, so a
change in the weighting cannot pass unnoticed.
"""
import os

os.environ.setdefault("DATABASE_URL", "sqlite:////tmp/kw_expand_test.db")
os.environ.setdefault("SECRET_KEY", "test-secret-key")

import datetime as dt  # noqa: E402

import pytest  # noqa: E402

from app.main import app  # noqa: E402,F401  (imports the app, creates the tables)

from app.core.keywords import expand as E  # noqa: E402


# --- the word list and the question pattern ---------------------------------

def test_the_stopword_list_is_ours_and_big_enough():
    assert len(E.AR_STOPWORDS) >= 80          # parent's floor
    for w in ("من", "علي", "عن", "هذا", "كان", "هل"):
        assert w in E.AR_STOPWORDS, w


def test_stopwords_survive_normalisation():
    # "على" is written with alef maqsura in the list and "ي" after normalisation
    assert "علي" in E.AR_STOPWORDS
    assert "على" not in E.AR_STOPWORDS


def test_tokens_drop_stopwords_and_short_noise():
    assert E.tokens("كود خصم نمشي من على الموقع") == ["كود", "خصم", "نمشي", "الموقع"]
    assert E.tokens("و في ب") == []           # one-letter words are noise


def test_tokens_normalise_the_alef_and_the_ya():
    assert E.tokens("أفضل عروض") == ["افضل", "عروض"]
    assert E.tokens("مصطفى") == ["مصطفي"]


def test_diacritics_do_not_create_a_second_word():
    assert E.tokens("خَصْم") == E.tokens("خصم")


@pytest.mark.parametrize("q", ["هل كود خصم نمشي شغال", "كيف أحسب الخصم",
                               "إزاي أستخدم الكوبون", "ليه السعر غالي",
                               "ليش ما فيش خصم", "أفضل كود خصم",
                               "أرخص متجر", "كام سعر الشحن",
                               "متى ينزل الخصم", "فين ألاقي الكوبون",
                               "إيه أفضل عرض"])
def test_the_question_pattern_sees_every_arabic_question_word(q):
    assert E.is_question(q) is True


def test_a_plain_phrase_is_not_a_question():
    for q in ("كود خصم نمشي", "خصم 20% على الملابس"):
        assert E.is_question(q) is False


# --- the counting -----------------------------------------------------------

def test_a_pair_scores_the_impressions_of_the_queries_that_used_it():
    queries = [("كود خصم نمشي", 900), ("كود خصم نون", 700),
               ("كود خصم نمشي 2026", 300), ("كوبون خصم نمشي", 400)]
    ideas = {i["keyword"]: i for i in E.build_ideas(queries)}
    # "كود خصم" appears in the first three: 900 + 700 + 300
    assert ideas["كود خصم"]["score"] == 1900.0
    assert ideas["كود خصم"]["support"] == 3
    # "خصم نمشي" appears in three of them too, but different ones
    assert ideas["خصم نمشي"]["score"] == 1600.0
    assert ideas["خصم نمشي"]["support"] == 3


def test_a_phrase_seen_once_is_not_an_idea():
    ideas = E.build_ideas([("كود خصم نمشي", 900), ("عرض فريد لمرة واحدة", 500)])
    assert "عرض فريد" not in {i["keyword"] for i in ideas}


def test_no_keyword_is_repeated():
    ideas = E.build_ideas([("كود خصم نمشي", 900), ("كود خصم نون", 700),
                           ("كود خصم نمشي 2026", 300)])
    keys = [i["keyword"] for i in ideas]
    assert len(keys) == len(set(keys))


def test_the_question_forms_are_grammatical_ones():
    ideas = E.build_ideas([("كود خصم نمشي", 900), ("كود خصم نون", 700)])
    questions = [i["keyword"] for i in ideas if i["source"] == "gsc_question"]
    assert questions
    assert all(q.startswith(("هل ", "أفضل ")) for q in questions)
    assert not any(q.startswith("كيف ") for q in questions)


def test_the_cap_is_respected():
    queries = [(f"كود خصم متجر{i} فرع{i}", 100 + i) for i in range(200)]
    assert len(E.build_ideas(queries, max_ideas=25)) <= 25


def test_ideas_are_ordered_by_score():
    ideas = E.build_ideas([("كود خصم نمشي", 900), ("كود خصم نون", 700),
                           ("كوبون خصم نمشي", 400)])
    scores = [i["score"] for i in ideas]
    assert scores == sorted(scores, reverse=True)


def test_every_idea_says_where_it_came_from():
    for i in E.build_ideas([("كود خصم نمشي", 900), ("كود خصم نون", 700)]):
        assert i["source"] in {"gsc_pair", "gsc_question", "gsc_short"}
        assert i["support"] >= E.MIN_SUPPORT


# --- advertools is an accelerator, not a requirement ------------------------

def test_the_counts_are_the_same_without_advertools(monkeypatch):
    queries = [("كود خصم نمشي", 900), ("كود خصم نون", 700), ("كوبون خصم", 400)]
    with_adv = E.build_ideas(queries)
    monkeypatch.setattr(E, "_adv", None)
    without = E.build_ideas(queries)
    assert with_adv == without


def test_a_broken_advertools_never_breaks_the_expansion(monkeypatch):
    class Boom:
        def word_frequency(self, *a, **k):
            raise RuntimeError("boom")

    monkeypatch.setattr(E, "_adv", Boom())
    ideas = E.build_ideas([("كود خصم نمشي", 900), ("كود خصم نون", 700)])
    assert ideas and ideas[0]["keyword"] == "كود خصم"


# --- reading our own queries ------------------------------------------------

def _project():
    from app.db.models import Project
    from app.db.session import SessionLocal
    from app.web import auth

    db = SessionLocal()
    user = db.query(auth.User).filter_by(email="kw@zuhoor.dev").first()
    if not user:
        user = auth.create_user(db, "kw@zuhoor.dev", "Passw0rd-kw", confirmed=True)
    proj = Project(user_id=user.id, name="kw", base_url="https://kw.test")
    db.add(proj)
    db.commit()
    db.refresh(proj)
    pid = proj.id
    db.close()
    return pid


def test_expand_reads_the_window_and_sums_the_dates():
    from app.db.models import GscQuery
    from app.db.session import SessionLocal

    pid = _project()
    db = SessionLocal()
    db.query(GscQuery).filter_by(project_id=pid).delete()
    today = dt.date(2026, 12, 6)
    day = dt.datetime.combine(today - dt.timedelta(days=3), dt.time.min)
    old = dt.datetime.combine(today - dt.timedelta(days=E.WINDOW_DAYS + 5), dt.time.min)
    for query, imp, when in (("كود خصم نمشي", 500, day),
                             ("كود خصم نمشي", 400, day),
                             ("كود خصم نون", 700, day),
                             ("كود خصم قديم جدا", 9999, old)):  # outside the window
        db.add(GscQuery(project_id=pid, date=when, query=query,
                        page="https://kw.test/", impressions=imp, clicks=0))
    db.commit()
    rows = dict(E.load_queries(db, pid, today=today))
    assert rows["كود خصم نمشي"] == 900        # the two rows are summed
    assert "كود خصم قديم جدا" not in rows     # outside the window
    ideas = E.expand(db, pid, today=today)
    db.close()
    assert ideas and ideas[0]["keyword"] == "كود خصم"
    assert ideas[0]["score"] == 1600.0        # 900 + 700


def test_a_project_with_no_queries_expands_to_nothing():
    from app.db.session import SessionLocal

    pid = _project()
    db = SessionLocal()
    out = E.expand(db, pid, today=dt.date(2026, 12, 6))
    db.close()
    assert out == []


# --- the tab that shows them (item 81) --------------------------------------

def test_the_keywords_tab_shows_the_ideas():
    """The module existed and nothing called it. This is the wiring: a project
    with GSC queries must show an idea on /projects/<id>/keywords."""
    import datetime as _dt
    from fastapi.testclient import TestClient
    from app.db.models import GscQuery
    from app.db.session import SessionLocal
    from app.main import app as _app
    from app.web import auth

    client = TestClient(_app)
    db = SessionLocal()
    user = db.query(auth.User).filter_by(email="kwtab@zuhoor.dev").first()
    if not user:
        user = auth.create_user(db, "kwtab@zuhoor.dev", "Passw0rd-kwtab", confirmed=True)
    from app.db.models import Project
    proj = Project(user_id=user.id, name="kwtab", base_url="https://kwtab.test")
    db.add(proj)
    db.commit()
    db.refresh(proj)
    pid = proj.id
    db.query(GscQuery).filter_by(project_id=pid).delete()
    when = _dt.datetime.combine(_dt.date.today() - _dt.timedelta(days=2), _dt.time.min)
    for q, imp in (("كود خصم نمشي", 900), ("كود خصم نون", 700), ("كود خصم نمشي 2026", 300)):
        db.add(GscQuery(project_id=pid, date=when, query=q,
                        page="https://kwtab.test/", impressions=imp, clicks=0))
    db.commit()
    db.close()

    client.post("/login", data={"email": "kwtab@zuhoor.dev", "password": "Passw0rd-kwtab"})
    r = client.get(f"/projects/{pid}/keywords?f=all")
    assert r.status_code == 200
    html = r.text
    assert "أفكار كلمات" in html or "Keyword ideas" in html
    assert "كود خصم" in html            # the top pair, from the real rows
    assert "هل كود خصم" in html          # the question form

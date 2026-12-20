"""Item 63: the OpenAEO layer on /aeo.

OpenAEO (MIT) separates mentions, citations and recommendations, and prints
two things this screen counted but never showed: the questions where nobody is
recommended, and names the answers repeat that we do not track. Both stay
evidence-first — an untracked name is a candidate for a person, never a fact.
"""
from app.core.aeo import score


def _row(qid, question, evidence="", nobody=False, mentioned=False):
    return {"qid": qid, "question": question, "evidence": evidence,
            "nobody_recommended": nobody, "mentioned": mentioned}


def test_open_questions_are_listed_not_just_counted():
    rows = [_row("q1", "أفضل كود خصم نون", nobody=True),
            _row("q2", "أفضل موقع كوبونات", evidence="نرشّح Couponatkom", mentioned=True)]
    out = score.nobody_questions(rows)
    assert [r["qid"] for r in out] == ["q1"]


def test_an_untracked_name_carries_the_sentence_it_came_from():
    rows = [_row("q1", "أفضل كوبونات",
                 evidence="I recommend Almowafir for Saudi Arabia.")]
    out = score.untracked_candidates(rows, "Couponatkom", [])
    names = [u["name"] for u in out]
    assert "Almowafir" in names
    got = next(u for u in out if u["name"] == "Almowafir")
    assert "Almowafir" in got["evidence"]


def test_the_brand_and_tracked_competitors_are_not_candidates():
    rows = [_row("q1", "q", evidence="Couponatkom beats Almowafir and Noon.")]
    out = score.untracked_candidates(rows, "Couponatkom", ["Almowafir"])
    names = [u["name"].lower() for u in out]
    assert "couponatkom" not in names
    assert "almowafir" not in names
    assert "noon" not in names


def test_chatbots_and_common_words_are_not_brands():
    rows = [_row("q1", "q", evidence="Ask ChatGPT or Claude for the Best code.")]
    out = score.untracked_candidates(rows, "Couponatkom", [])
    assert [u["name"].lower() for u in out] == []

"""Collecting answers: a clean prompt, samples, and a ceiling that says why."""
from app.core.aeo.answers import clean_system_prompt, collect
from app.core.aeo.prompts import build_questions


def _qs(n=3):
    rows = build_questions(brand="ظهور", category="أدوات سيو", competitors=["SEMrush"],
                           locale="ar", limit=30)
    return rows[:n]


def _asker(log):
    def ask(text, system, sample):
        log.append((text, system, sample))
        return f"answer {sample} to {text}"
    return ask


def test_every_question_is_asked_and_every_answer_kept():
    log = []
    out = collect(_qs(3), _asker(log), samples=1, top_samples=1)
    assert out["questions"] == 3
    assert out["answered"] == 3
    assert all(a["text"].startswith("answer") for a in out["answers"])


def test_the_top_questions_get_three_samples():
    log = []
    out = collect(_qs(3), _asker(log), samples=1, top_samples=3, top_n=2)
    per_q = {}
    for a in out["answers"]:
        per_q[a["question_id"]] = per_q.get(a["question_id"], 0) + 1
    first_two = list(per_q.values())[:2]
    assert first_two == [3, 3], per_q
    assert list(per_q.values())[2] == 1


def test_the_system_prompt_never_describes_our_product():
    for locale in ("ar", "en"):
        prompt = clean_system_prompt(locale)
        assert "ظهور" not in prompt and "Zuhoor" not in prompt
        assert prompt.strip()


def test_the_ceiling_stops_in_order_and_says_why():
    out = collect(_qs(5), _asker([]), samples=1, top_samples=1, max_answers=2)
    assert out["answered"] == 2
    assert "max_answers=2" in out["stopped"]
    assert "question 3/5" in out["stopped"]


def test_an_empty_answer_is_counted_not_dropped():
    out = collect(_qs(2), lambda t, s, i: "", samples=1, top_samples=1)
    assert out["empty"] == 2
    assert out["answered"] == 2

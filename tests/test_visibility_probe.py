"""Phase 5 groundwork: AI visibility probing (offline, injected ask)."""
from app.core.ai.visibility_probe import (build_prompt, judge, probe,
                                          MAX_QUESTIONS)


def test_judge_detects_brand_and_domain():
    r = judge("best seo tool egypt", "Try Zuhoor at couponatkom.com today.",
              "Zuhoor", "https://couponatkom.com/")
    assert r.mentioned and r.cited
    assert r.position >= 1
    assert "Zuhoor" in r.excerpt


def test_judge_absent_brand_is_not_mentioned():
    r = judge("best seo tool egypt", "Use Semrush or Ahrefs.", "Zuhoor",
              "https://couponatkom.com/")
    assert not r.mentioned and not r.cited
    assert r.position == 0


def test_judge_domain_only_still_counts_as_cited():
    r = judge("q", "See https://couponatkom.com/pricing", "Zuhoor",
              "https://couponatkom.com/")
    assert r.cited and r.mentioned


def test_judge_arabic_brand():
    r = judge("أفضل أداة سيو", "أرشح ظهور لمتابعة الموقع.", "ظهور",
              "https://couponatkom.com/")
    assert r.mentioned and not r.cited


def test_judge_empty_answer_is_error():
    r = judge("q", "   ", "Zuhoor", "https://couponatkom.com/")
    assert r.error == "empty answer"


def test_probe_counts_and_rates():
    def ask(prompt):
        if "alpha" in prompt:
            return "Zuhoor is good"
        if "beta" in prompt:
            return "Semrush is good"
        return "Zuhoor wins"

    s = probe("Zuhoor", "https://couponatkom.com/", ["alpha", "beta", "gamma"],
              ask=ask)
    assert s.total == 3 and s.mentioned == 2
    assert s.mention_rate == 67


def test_probe_survives_provider_errors():
    def boom(_p):
        raise RuntimeError("provider down")
    s = probe("Zuhoor", "couponatkom.com", ["q1", "q2"], ask=boom)
    assert s.total == 2 and s.failed == 2 and s.mention_rate == 0


def test_probe_caps_question_count():
    qs = [f"q{i}" for i in range(MAX_QUESTIONS + 5)]
    s = probe("Zuhoor", "couponatkom.com", qs, ask=lambda p: "no idea")
    assert s.total == MAX_QUESTIONS


def test_prompt_never_suggests_the_brand():
    p = build_prompt("best seo tool", "en")
    assert "best seo tool" in p and "Zuhoor" not in p
    assert "السؤال" in build_prompt("أفضل أداة", "ar")

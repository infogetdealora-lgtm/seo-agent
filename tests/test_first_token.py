"""Item 78: the fastest provider this account measured answers first.

On the live build gemini took 10.3s to its first token while groq answered in
0.9s, and the chat always walked the standard order — so the person waited
behind a model that was queueing (Fathi, 2026-12-05).
"""
from app.core.ai import router as R


def _keys(*names):
    return {n: {"key": "k-" + n, "model": ""} for n in names}


def test_with_no_measurements_the_standard_order_stands():
    R.reset_state()
    # groq leads the standard order since 2026-12-05 (Ahmed)
    assert R.order(_keys("gemini", "groq", "cohere")) == ["groq", "gemini", "cohere"]


def test_one_measurement_is_not_enough_to_reorder():
    R.reset_state()
    R.note_latency("gemini", 900)
    assert R.order(_keys("gemini", "groq")) == ["groq", "gemini"]


def test_the_measured_fast_provider_goes_first():
    R.reset_state()
    R.note_latency("gemini", 10300)
    R.note_latency("groq", 900)
    assert R.order(_keys("gemini", "groq", "cohere")) == ["groq", "gemini", "cohere"]


def test_unmeasured_providers_keep_their_place_after_the_measured_ones():
    R.reset_state()
    R.note_latency("gemini", 5000)
    R.note_latency("groq", 1000)
    # unmeasured providers keep the standard order among themselves:
    # openrouter comes before cohere in FALLBACK_ORDER
    assert R.order(_keys("gemini", "groq", "cohere", "openrouter")) == \
        ["groq", "gemini", "openrouter", "cohere"]


def test_the_ewma_follows_a_provider_that_slowed_down():
    R.reset_state()
    R.note_latency("groq", 900)
    R.note_latency("groq", 9000)   # 900 + 0.4 * 8100 = 4140
    R.note_latency("gemini", 3000)
    assert R.order(_keys("gemini", "groq")) == ["gemini", "groq"]


def test_a_bad_measurement_is_ignored():
    R.reset_state()
    R.note_latency("groq", None)
    R.note_latency("groq", "abc")
    R.note_latency("groq", 0)
    assert R.latency("groq") is None

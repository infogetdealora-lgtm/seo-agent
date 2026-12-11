"""One check can run on several free engines, and each row keeps its engine."""
import os
os.environ.setdefault("DATABASE_URL", "sqlite:////tmp/vis_multi_test.db")
os.environ.setdefault("SECRET_KEY", "test-secret-key")

from app.web.routes_ai import (VIS_ENGINES, VIS_ENGINE_OPEN, _vis_engine_stats)


class _Row:
    def __init__(self, provider, mentioned, cited, model="m", secs=1.0):
        self.provider, self.mentioned, self.cited = provider, mentioned, cited
        self.model, self.secs = model, secs


def test_groq_and_openrouter_are_open_gemini_and_cloudflare_are_not():
    assert VIS_ENGINE_OPEN["groq"] is True
    assert VIS_ENGINE_OPEN["openrouter"] is True
    assert VIS_ENGINE_OPEN["gemini"] is False
    assert VIS_ENGINE_OPEN["cloudflare"] is False
    assert set(VIS_ENGINES) >= {"groq", "openrouter", "gemini", "cloudflare"}


def test_stats_are_per_engine():
    rows = [_Row("groq", True, True), _Row("groq", False, False),
            _Row("openrouter", False, False)]
    stats = {s["engine"]: s for s in _vis_engine_stats(rows)}
    assert stats["groq"]["answers"] == 2 and stats["groq"]["mentioned"] == 1
    assert stats["groq"]["rate"] == 50
    assert stats["openrouter"]["answers"] == 1 and stats["openrouter"]["rate"] == 0


def test_stats_carry_the_model_and_the_average_seconds():
    stats = _vis_engine_stats([_Row("groq", True, True, model="openai/gpt-oss-120b", secs=2.0),
                               _Row("groq", False, False, model="openai/gpt-oss-120b", secs=4.0)])
    assert stats[0]["model"] == "openai/gpt-oss-120b"
    assert stats[0]["secs"] == 3.0

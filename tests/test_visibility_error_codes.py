"""The AI-answers page must say why a run failed, not "something went wrong"."""
import os
os.environ.setdefault("DATABASE_URL", "sqlite:////tmp/vis_err_test.db")
os.environ.setdefault("SECRET_KEY", "test-secret-key")

from app.core.ai.visibility_probe import ProbeResult, ProbeSummary
from app.web.routes_ai import _probe_fail_code


def _summary(*errors):
    s = ProbeSummary()
    for e in errors:
        s.total += 1
        s.failed += 1
        s.results.append(ProbeResult(question="q", error=e))
    return s


def test_timeout_is_named():
    assert _probe_fail_code(_summary("LLMError: timeout", "LLMError: timeout")) == "timeout"


def test_rate_limit_balance_and_key():
    assert _probe_fail_code(_summary("LLMRateLimit: rate limit")) == "rate_limit"
    assert _probe_fail_code(_summary("LLMBalanceExhausted: quota")) == "balance"
    assert _probe_fail_code(_summary("LLMInvalidKey: invalid key 401")) == "invalid_key"


def test_unknown_falls_back_to_error():
    assert _probe_fail_code(_summary("RuntimeError: boom")) == "error"
    assert _probe_fail_code(_summary("")) == "error"


def test_probe_keeps_the_provider_message():
    def ask(_p):
        raise RuntimeError("timeout")
    out = __import__("app.core.ai.visibility_probe", fromlist=["probe"]).probe(
        "Zuhoor", "zuhoor.app", ["q1"], ask, "ar")
    assert out.failed == 1
    assert "timeout" in out.results[0].error

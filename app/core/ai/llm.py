"""Provider-agnostic LLM interface (owner decision: API key only, no
subscription linking; model name from env; pluggable providers).
Phase 1 ships the interface only; generators arrive in Phase 4.
Balance exhaustion must surface to the user as:
"balance finished - check your balance at the provider" (AR/EN)."""
from app.config import get_settings


class LLMError(Exception):
    pass


class LLMBalanceExhausted(LLMError):
    user_message_ar = "خلص رصيدك — راجع رصيدك عند مزوّد الخدمة"
    user_message_en = "Your balance is finished - check your balance at the provider"


class LLMClient:
    def complete(self, prompt: str, lang: str = "ar", dialect: str = "msa") -> str:
        raise NotImplementedError


class NoopClient(LLMClient):
    def complete(self, prompt: str, lang: str = "ar", dialect: str = "msa") -> str:
        raise LLMError("No LLM provider configured")


def get_client() -> LLMClient:
    s = get_settings()
    if s.llm_provider in ("", "none"):
        return NoopClient()
    # anthropic/openai/gemini adapters plug in here (Phase 4)
    return NoopClient()

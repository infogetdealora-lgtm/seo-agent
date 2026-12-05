"""A normal answer leaves a row too (item 77).

Only a fallback used to write to debug_errors, so a clean answer and a
truncated one looked identical from outside: Fathi asked a question on the
live build at 00:45 and found no new row at all (8a1e8214, 2026-12-06).
"""
import os

os.environ.setdefault("DATABASE_URL", "sqlite:////tmp/ai_answer_log.db")
os.environ.setdefault("SECRET_KEY", "test-secret-key")
from app.core.ai import providers as P  # noqa: E402
from app.db.models import Base  # noqa: E402
from app.db.session import engine  # noqa: E402
from app.db.models import DebugError  # noqa: E402
from app.db.session import SessionLocal  # noqa: E402
from app.web.routes_ai import _log_answer  # noqa: E402


Base.metadata.create_all(engine)


class _User:
    email = "log-probe@zuhoor.dev"


def test_a_model_answer_is_recorded_with_model_finish_reason_and_size():
    P.LAST_TIMING.clear()
    P.LAST_TIMING.update({"model": "openai/gpt-oss-120b", "finish_reason": "stop",
                          "chunks": 42, "first_token_ms": 310, "total_ms": 1900})
    _log_answer("groq", "أهم حاجة تراجعها هي نص بديل لكل الصورة", "chat/stream", _User())

    db = SessionLocal()
    try:
        row = (db.query(DebugError).filter_by(where="ai answer")
               .order_by(DebugError.id.desc()).first())
        assert row is not None, "a normal answer must leave a row"
        assert "provider=groq" in row.extra
        assert "model=openai/gpt-oss-120b" in row.extra
        assert "finish_reason=stop" in row.extra
        assert "chunks=42" in row.extra
        assert row.user_email == "log-probe@zuhoor.dev"
        assert "chars=" in row.extra
    finally:
        db.close()


def test_the_row_carries_no_key_material():
    P.LAST_TIMING.clear()
    P.LAST_TIMING.update({"model": "openai/gpt-oss-120b", "finish_reason": "length"})
    _log_answer("groq", "x" * 50, "chat/stream", _User())

    db = SessionLocal()
    try:
        row = (db.query(DebugError).filter_by(where="ai answer")
               .order_by(DebugError.id.desc()).first())
        assert "key" not in row.extra.lower()
        assert "sk-" not in row.extra
        assert "chars=50" in row.extra
    finally:
        db.close()

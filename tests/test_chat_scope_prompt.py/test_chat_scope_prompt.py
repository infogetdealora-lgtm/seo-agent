"""The chat must answer the questions the app itself suggests.

Measured on the live build 7ad1d8ce (parent, 2026-12-06): the app offers
«بماذا أبدأ هذا الأسبوع؟» in the empty chat, and asking it verbatim got
"عذرًا، أنا أستطيع المساعدة فقط في موضوع تحسين محركات البحث…" — the prompt
said "only about this site's SEO", so the model read the suggested question
as out of scope. An explicit SEO question answered fine (2,884 chars).
"""
import inspect

from app.core.ai import chat_context


def test_the_prompt_allows_the_suggested_questions():
    src = inspect.getsource(chat_context)
    assert "including the open" in src and "suggests" in src
    assert "what do I start with this week?" in src


def test_the_prompt_still_keeps_the_scope():
    src = inspect.getsource(chat_context)
    assert "nothing to do with this site's SEO" in src
    assert "only about this site's SEO" not in src

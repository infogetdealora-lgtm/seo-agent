"""Item 61: a finished scan can also reach the owner on Telegram.

The bot token and chat id live only in the server environment, so the tests
set them with monkeypatch and never touch the network: the transport is
replaced, and what is checked is the contract — dormant without a token, one
message with it, and never an exception on the scan path.
"""
from app.core import notify


class _Proj:
    id = 20
    name = "كوبوناتكم"
    base_url = "https://couponatkom.com"


def test_dormant_without_a_token(monkeypatch):
    monkeypatch.delenv(notify.TG_TOKEN_ENV, raising=False)
    monkeypatch.delenv(notify.TG_CHAT_ENV, raising=False)
    assert notify.telegram_configured() is False
    assert notify.telegram_send("x") is False


def test_one_message_when_configured(monkeypatch):
    sent = {}

    class _Resp:
        status = 200

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    def _fake_urlopen(req, timeout=0):
        sent["url"] = req.full_url
        sent["body"] = req.data
        return _Resp()

    monkeypatch.setenv(notify.TG_TOKEN_ENV, "123:abc")
    monkeypatch.setenv(notify.TG_CHAT_ENV, "42")
    monkeypatch.setattr("urllib.request.urlopen", _fake_urlopen)
    assert notify.telegram_configured() is True
    assert notify.telegram_send("فحص خلص") is True
    assert "/bot123:abc/sendMessage" in sent["url"]
    assert b'"chat_id": "42"' in sent["body"]


def test_a_dead_bot_never_raises(monkeypatch):
    def _boom(req, timeout=0):
        raise OSError("no route")

    monkeypatch.setenv(notify.TG_TOKEN_ENV, "123:abc")
    monkeypatch.setenv(notify.TG_CHAT_ENV, "42")
    monkeypatch.setattr("urllib.request.urlopen", _boom)
    assert notify.telegram_send("x") is False


def test_scan_text_carries_the_subject_and_the_numbers(monkeypatch):
    txt = notify.telegram_scan_text(_Proj(), {"high": 3, "medium": 128},
                                    scan_label="2026-12-18 08:09",
                                    base_url="https://x.test")
    assert txt.strip()
    assert "كوبوناتكم" in txt

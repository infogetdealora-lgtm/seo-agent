import os
import sys
from pathlib import Path

# Saved provider keys are encrypted at rest; without a key every key decrypts
# to "" and a chat test looks like "no key on the account".
os.environ.setdefault("ENCRYPTION_KEY", "3rZ8kM0aWQ2yTn5vBc1xLp7dHs4jFg6uKe9oRi2tYq8=")
# The auto-tick runs a real crawl in a background thread; tests turn it off
# and call kick()/tick_once() directly instead.
os.environ.setdefault("CRAWL_AUTOTICK_ENABLED", "0")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


import pytest as _pytest


@_pytest.fixture(autouse=True)
def _csrf_token_auto(monkeypatch):
    """Every test POST carries a valid CSRF token (parent, 2026-12-05).

    CSRF is enforced for real, so a bare POST is refused; tests that prove the
    refusal post through a raw client (see tests/test_csrf.py)."""
    from starlette.testclient import TestClient
    from app.web import csrf

    orig = TestClient.post

    def _cookie(client, name):
        for c in client.cookies.jar:
            if c.name == name:
                return c.value
        return None

    def post(self, url, *a, **kw):
        if getattr(self, "_csrf_off", False):  # a test proving the refusal
            return orig(self, url, *a, **kw)
        src = _cookie(self, csrf.SESSION_COOKIE) or _cookie(self, csrf.COOKIE)
        if not src:
            src = "test-csrf-source"
            self.cookies.set(csrf.COOKIE, src)
        token = csrf.token_from_source(src)
        if "json" in kw or "content" in kw:  # JSON/raw POSTs use the header
            headers = dict(kw.get("headers") or {})
            headers.setdefault(csrf.HEADER, token)
            kw["headers"] = headers
        else:
            data = kw.get("data")
            if isinstance(data, dict):
                if csrf.FIELD not in data:
                    kw["data"] = {**data, csrf.FIELD: token}
            elif data is None:
                kw["data"] = {csrf.FIELD: token}
        return orig(self, url, *a, **kw)

    monkeypatch.setattr(TestClient, "post", post)
    yield


@_pytest.fixture(autouse=True)
def _suggest_offline(monkeypatch):
    """Google Autocomplete is stubbed in tests (2026-12-08).

    A unit test must not depend on the network or on Google's uptime, and the
    keywords pull now records a suggestion count for every term it asks about.
    """
    try:
        from app.core.connectors import suggest as _suggest
    except Exception:  # pragma: no cover - import guard only
        return
    monkeypatch.setattr(_suggest, "fetch_suggestions",
                        lambda term, hl="ar", gl="eg": [])

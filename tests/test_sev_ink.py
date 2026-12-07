"""Severity chip ink, 2026-12-07.

The same chip rendered two colours: /projects/20 showed #8C1D18 (hard-coded in
tokens.css and app.css) while /projects/20/report showed #6F1D16
(--p-danger-ink). The ink now comes from the token everywhere, so one value
cannot drift from the other.
"""
import os

os.environ.setdefault("DATABASE_URL", "sqlite:////tmp/sev_ink_test.db")
os.environ.setdefault("SECRET_KEY", "test-secret-key")

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.main import app  # noqa: E402


@pytest.fixture()
def client():
    return TestClient(app, follow_redirects=False)


def test_sev_ink_comes_from_the_danger_token(client):
    tokens = client.get("/static/tokens.css").text
    app_css = client.get("/static/app.css").text

    assert "--sev-high-ink: var(--p-danger-ink)" in tokens
    assert ".sev-high { background: var(--p-danger-tint); color: var(--p-danger-ink); }" in app_css
    assert ".sev-critical { background: var(--p-danger-tint); color: var(--p-danger-ink); }" in app_css

    assert "#8C1D18" not in tokens, "the chip ink must not be hard-coded"
    assert "#8C1D18" not in app_css, "the chip ink must not be hard-coded"
    assert "--p-danger-ink:  #6F1D16" in tokens

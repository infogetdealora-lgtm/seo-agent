from fastapi.testclient import TestClient
from app.main import app
from app.core import authlimit


def test_password_login_locks_after_10_failures():
    authlimit.reset()
    c = TestClient(app, follow_redirects=False)
    import time
    real = time.sleep
    time.sleep = lambda s: None
    try:
        for _ in range(10):
            r = c.post("/login", data={"email": "nobody@example.com", "password": "x"})
            assert r.headers["location"] == "/login?err=1"
        r = c.post("/login", data={"email": "nobody@example.com", "password": "x"})
        assert r.headers["location"] == "/login?err=locked"
    finally:
        time.sleep = real
        authlimit.reset()


def test_code_requests_and_verify_are_capped():
    authlimit.reset()
    c = TestClient(app, follow_redirects=False)
    for _ in range(5):
        c.post("/login/code", data={"email": "a@example.com"})
    r = c.post("/login/code", data={"email": "a@example.com"})
    assert r.headers["location"] == "/login?err=locked"
    for _ in range(15):
        c.post("/verify", data={"email": "b@example.com", "code": "000000", "purpose": "login"})
    r = c.post("/verify", data={"email": "b@example.com", "code": "000000", "purpose": "login"})
    assert "err=locked" in r.headers["location"]
    authlimit.reset()


def test_delay_is_progressive_and_capped():
    assert authlimit.delay_for(2) == 0 and authlimit.delay_for(4) == 2 and authlimit.delay_for(50) == 3

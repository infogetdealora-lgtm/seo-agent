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
    assert authlimit.delay_for(2) == 0 and authlimit.delay_for(3) == 1 and authlimit.delay_for(4) == 2 and authlimit.delay_for(50) == 2


def test_xff_uses_last_value_and_forged_header_cannot_dodge_limit():
    from app.core.freescan import client_ip

    class R:
        headers = {"x-forwarded-for": "6.6.6.6, 203.0.113.9"}
        client = None
    assert client_ip(R()) == "203.0.113.9"

    class CF:
        headers = {"cf-connecting-ip": "198.51.100.20", "x-forwarded-for": "6.6.6.6, 172.70.1.1"}
        client = None
    assert client_ip(CF()) == "198.51.100.20"
    authlimit.reset()
    c = TestClient(app, follow_redirects=False)
    import time
    real = time.sleep
    time.sleep = lambda s: None
    try:
        for i in range(10):
            c.post("/login", data={"email": "v@example.com", "password": "x"},
                   headers={"x-forwarded-for": f"9.9.9.{i}, 203.0.113.9"})
        r = c.post("/login", data={"email": "v@example.com", "password": "x"},
                   headers={"x-forwarded-for": "1.2.3.4, 203.0.113.9"})
        assert r.headers["location"] == "/login?err=locked"
        # a different real client is not locked out of the same email
        r = c.post("/login", data={"email": "v@example.com", "password": "x"},
                   headers={"x-forwarded-for": "1.2.3.4, 198.51.100.7"})
        assert r.headers["location"] == "/login?err=1"
    finally:
        time.sleep = real
        authlimit.reset()

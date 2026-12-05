"""CSRF (parent, 2026-12-05): token bound to the session, hidden field in
every POST form, server check on the way in. Staged enforcement: /admin/* and
/projects/* today."""
import os
import re
from pathlib import Path

os.environ.setdefault("DATABASE_URL", "sqlite:////tmp/csrf_test.db")
os.environ.setdefault("SECRET_KEY", "test-secret-key")
from fastapi.testclient import TestClient  # noqa: E402

from app.main import app  # noqa: E402
from app.web import auth, csrf  # noqa: E402

client = TestClient(app)
TEMPLATES = Path(__file__).resolve().parent.parent / "app" / "web" / "templates"


def _user(email="csrf@zuhoor.dev"):
    from app.db.models import Project
    from app.db.session import SessionLocal

    db = SessionLocal()
    u = db.query(auth.User).filter_by(email=email).first()
    if not u:
        u = auth.create_user(db, email, "Passw0rd-csrf", confirmed=True)
    p = Project(user_id=u.id, name="csrf", base_url="https://csrf.test")
    db.add(p)
    db.commit()
    db.refresh(p)
    pid = p.id
    db.close()
    return email, pid


def _cookie(name):
    for c in client.cookies.jar:
        if c.name == name:
            return c.value
    return None


def _login():
    email, pid = _user()
    client.post("/login", data={"email": email, "password": "Passw0rd-csrf"})
    return email, pid


def test_post_without_token_is_refused():
    _, pid = _login()
    r = client.request("POST", f"/projects/{pid}/crawl", data={}, follow_redirects=False)
    assert r.status_code == 403 and "csrf" in r.text.lower()


def test_post_with_wrong_token_is_refused():
    _, pid = _login()
    r = client.request("POST", f"/projects/{pid}/crawl",
                       data={"csrf_token": "0" * 40}, follow_redirects=False)
    assert r.status_code == 403


def test_post_with_session_token_passes_the_check():
    _, pid = _login()
    tok = csrf.token_from_source(_cookie(csrf.SESSION_COOKIE))
    r = client.request("POST", f"/projects/{pid}/crawl",
                       data={"csrf_token": tok}, follow_redirects=False)
    assert r.status_code != 403


def test_admin_paths_are_protected_too():
    _login()
    r = client.request("POST", "/admin/users", data={}, follow_redirects=False)
    assert r.status_code == 403


def test_header_token_works_for_json_posts():
    _, pid = _login()
    tok = csrf.token_from_source(_cookie(csrf.SESSION_COOKIE))
    r = client.request("POST", f"/projects/{pid}/chat/send",
                       json={"message": "hi"},
                       headers={csrf.HEADER: tok}, follow_redirects=False)
    assert r.status_code != 403


def test_out_of_scope_paths_still_work_without_a_token():
    r = client.request("POST", "/login",
                       data={"email": "nobody@x.test", "password": "x"},
                       follow_redirects=False)
    assert r.status_code != 403


def test_token_is_bound_to_the_session():
    assert csrf.token_from_source("session-one") != csrf.token_from_source("session-two")
    assert csrf.token_from_source("") == ""


def test_the_field_renders_as_a_real_input_not_escaped_text():
    _, pid = _login()
    r = client.get(f"/projects/{pid}")
    assert 'name="csrf_token"' in r.text
    assert "&lt;input" not in r.text


def test_every_post_form_carries_the_hidden_field():
    form_re = re.compile(r"<form\b[^>]*>", re.I)
    missing = []
    for f in sorted(TEMPLATES.rglob("*.html")):
        s = f.read_text()
        for m in form_re.finditer(s):
            tag = m.group(0).lower()
            if "method" in tag and "post" not in tag:
                continue
            window = s[m.end():m.end() + 140]
            if "csrf_field" not in window and "csrf_token" not in window:
                missing.append(f.name)
    assert missing == []


def test_seed_admin_never_touches_an_existing_password_when_env_is_empty():
    from app.db.models import User
    from app.db.session import SessionLocal
    from app.web import auth as _auth
    from app.config import get_settings

    db = SessionLocal()
    u = db.query(User).filter_by(email="keep@zuhoor.dev").first()
    if not u:
        u = User(email="keep@zuhoor.dev", password_hash=_auth.hash_password("MyOwnPass1"),
                 is_admin=True, email_confirmed=True)
        db.add(u)
        db.commit()
    before = u.password_hash
    s = get_settings()
    old_pw, old_email = s.admin_password, s.admin_email
    try:
        object.__setattr__(s, "admin_password", "")
        object.__setattr__(s, "admin_email", "keep@zuhoor.dev")
        _auth.seed_admin(db)
    finally:
        object.__setattr__(s, "admin_password", old_pw)
        object.__setattr__(s, "admin_email", old_email)
    db.expire_all()
    assert db.query(User).filter_by(email="keep@zuhoor.dev").first().password_hash == before
    db.close()

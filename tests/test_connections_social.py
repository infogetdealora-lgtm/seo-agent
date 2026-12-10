"""Defect 83: the social pixels on the connections screen.

The four platforms an owner already has ids for - Meta (Facebook and
Instagram share one pixel), TikTok, X, Snapchat - get a card on /connections.
Saving validates the id, fetches the live page, and the card reads back what
was stored, so nobody has to remember whether they typed it.
"""
import os

os.environ["DATABASE_URL"] = "sqlite:////tmp/connections_social.db"
os.environ.setdefault("ENCRYPTION_KEY", "3rZ8kM0aWQ2yTn5vBc1xLp7dHs4jFg6uKe9oRi2tYq8=")

import re  # noqa: E402

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402


@pytest.fixture()
def site():
    from app.main import app
    from app.db.session import Base, engine, SessionLocal
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    from app.db.models import CrawlRun, Project, User
    from app.web.auth import hash_password

    db = SessionLocal()
    db.add(User(email="social@example.com", password_hash=hash_password("Secret123!"),
                is_admin=True, email_confirmed=True))
    db.commit()
    user = db.query(User).filter_by(email="social@example.com").first()
    project = Project(user_id=user.id, name="Social", base_url="https://social.test",
                      default_language="ar", country="EG")
    db.add(project)
    db.commit()
    db.add(CrawlRun(project_id=project.id, status="done"))
    db.commit()
    pid = project.id
    db.close()

    c = TestClient(app)
    r = c.post("/login", data={"email": "social@example.com", "password": "Secret123!"},
               follow_redirects=False)
    assert r.status_code == 303
    c.pid = pid
    return c


def _csrf(client):
    html = client.get(f"/projects/{client.pid}/connections").text
    m = re.search(r'name="csrf_token" value="([^"]+)"', html)
    return m.group(1) if m else ""


def _post(client, **fields):
    data = {"csrf_token": _csrf(client)}
    data.update(fields)
    return client.post(f"/projects/{client.pid}/connections/social", data=data,
                       follow_redirects=False)


def test_the_card_is_on_the_connections_screen(site):
    html = site.get(f"/projects/{site.pid}/connections").text
    assert "/connections/social" in html
    for name in ("meta_id", "tiktok_id", "x_id", "snap_id"):
        assert f'name="{name}"' in html, name


def test_a_saved_pixel_is_read_back(site, monkeypatch):
    from app.core import tracking
    monkeypatch.setattr(tracking, "check_site",
                        lambda *a, **k: {"checked": True, "status": 200,
                                         "extra": {"meta": {"id_found": True,
                                                            "script_found": True}}})
    r = _post(site, meta_id="123456789012345")
    assert r.status_code == 303
    assert "social=saved" in r.headers["location"]
    html = site.get(f"/projects/{site.pid}/connections").text
    assert "123456789012345" in html


def test_a_wrong_id_is_refused_and_nothing_is_stored(site, monkeypatch):
    from app.core import tracking
    monkeypatch.setattr(tracking, "check_site", lambda *a, **k: {"checked": True})
    r = _post(site, meta_id="not-a-pixel")
    assert r.status_code == 303
    assert "err=bad_meta" in r.headers["location"]
    # the refusal has to read like a sentence, not a translation key
    html = site.get(f"/projects/{site.pid}/connections?err=bad_meta").text
    assert "conn.error.bad_meta" not in html
    assert "15" in html or "16" in html
    from app.db.session import SessionLocal
    from app.core.projsettings import get_value
    db = SessionLocal()
    try:
        assert not get_value(db, site.pid, "meta_pixel_id", "")
    finally:
        db.close()


def test_saving_the_social_card_leaves_ga4_alone(site, monkeypatch):
    from app.core import tracking
    monkeypatch.setattr(tracking, "check_site", lambda *a, **k: {"checked": True})
    from app.db.session import SessionLocal
    from app.core.projsettings import get_value, set_value
    db = SessionLocal()
    try:
        set_value(db, site.pid, "ga4_measurement_id", "G-ABC123XYZ")
    finally:
        db.close()
    r = _post(site, tiktok_id="CABCDEFGHIJKLMNOPQ")
    assert r.status_code == 303
    db = SessionLocal()
    try:
        assert get_value(db, site.pid, "ga4_measurement_id", "") == "G-ABC123XYZ"
        assert get_value(db, site.pid, "tiktok_pixel_id", "") == "CABCDEFGHIJKLMNOPQ"
    finally:
        db.close()

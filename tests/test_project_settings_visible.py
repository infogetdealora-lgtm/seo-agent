"""Project settings (name / URL / language / country) must be editable on a
project page even before its first crawl.

Regression: the settings block sat inside `{% if run %}`, so a brand-new
project had no way to fix its name or country until after a crawl.
"""
import os

os.environ["DATABASE_URL"] = "sqlite:////tmp/proj_settings_visible.db"

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402


@pytest.fixture()
def client():
    from app.main import app
    from app.db.session import Base, engine, SessionLocal
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    from app.db.models import Project, User
    from app.web.auth import hash_password

    db = SessionLocal()
    db.add(User(email="settings@example.com",
                password_hash=hash_password("Secret123!"),
                is_admin=True, email_confirmed=True))
    db.commit()
    user = db.query(User).filter_by(email="settings@example.com").first()
    db.add(Project(user_id=user.id, name="NoCrawlYet",
                   base_url="https://example.com",
                   default_language="ar", country="KW"))
    db.commit()
    pid = db.query(Project).first().id
    db.close()

    c = TestClient(app)
    r = c.post("/login", data={"email": "settings@example.com",
                               "password": "Secret123!"},
               follow_redirects=False)
    assert r.status_code == 303
    c.pid = pid
    return c


def test_settings_block_renders_before_first_crawl(client):
    r = client.get(f"/projects/{client.pid}")
    assert r.status_code == 200
    html = r.text
    assert 'class="card settings"' in html
    assert 'name="base_url"' in html
    assert 'name="country"' in html
    assert 'name="language"' in html
    # the saved country is preselected, not silently reset
    assert 'value="KW"' in html


def test_edit_project_before_first_crawl(client):
    r = client.post(f"/projects/{client.pid}/edit",
                    data={"name": "Renamed", "base_url": "https://example.org",
                          "language": "ar", "country": "EG"},
                    follow_redirects=False)
    assert r.status_code == 303
    from app.db.session import SessionLocal
    from app.db.models import Project
    db = SessionLocal()
    p = db.query(Project).filter_by(id=client.pid).first()
    assert p.name == "Renamed"
    assert p.country == "EG"
    db.close()

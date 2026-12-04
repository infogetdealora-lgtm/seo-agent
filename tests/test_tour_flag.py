"""The onboarding tour is remembered per account, not per browser."""
import os

os.environ.setdefault("DATABASE_URL", "sqlite:////tmp/tour_flag_test.db")
os.environ.setdefault("SECRET_KEY", "test-secret-key")
from fastapi.testclient import TestClient  # noqa: E402

from app.main import app  # noqa: E402

client = TestClient(app)
PW = "Passw0rd-tour"


def _user(email="tour@zuhoor.dev"):
    from app.db.session import SessionLocal
    from app.web import auth

    db = SessionLocal()
    user = db.query(auth.User).filter_by(email=email).first()
    if not user:
        user = auth.create_user(db, email, PW, confirmed=True)
    uid = user.id
    db.close()
    client.post("/login", data={"email": email, "password": PW})
    return uid


def test_tour_done_is_stored_on_the_account():
    uid = _user()
    assert client.post("/api/tour/done").status_code == 204
    assert client.post("/api/tour/done").status_code == 204  # idempotent

    from app.db.models import UserFlag
    from app.db.session import SessionLocal
    db = SessionLocal()
    rows = db.query(UserFlag).filter_by(user_id=uid, key="tour_done").all()
    assert len(rows) == 1
    db.close()


def test_page_carries_the_seen_flag():
    uid = _user("tour-b@zuhoor.dev")
    assert client.post("/api/tour/done").status_code == 204
    r = client.get("/")
    assert 'data-seen="1"' in r.text

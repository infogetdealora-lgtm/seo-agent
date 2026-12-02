"""Phase 2 client intake: validation, per-account isolation, timeline (real routes)."""
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.core import client_profile as cp
from app.db.models import Base, User, Project, ClientProfile, ClientEvent
from app.db.session import get_db
from app.main import app
from app.web import auth


def test_clean_domain_and_competitors():
    assert cp.clean_domain("https://www.Noon.com/ar/x?y=1") == "noon.com"
    assert cp.clean_domain("amazon.sa") == "amazon.sa"
    assert cp.clean_domain("javascript:alert(1)") is None
    assert cp.clean_domain("not a domain") is None
    assert cp.clean_domain("10.0.0.1") is None
    ok, bad = cp.parse_competitors("noon.com, www.noon.com\nfoo\nown.com", own_domain="https://own.com")
    assert ok == ["noon.com"] and bad == ["foo"]
    many = "\n".join(f"s{i}.com" for i in range(15))
    ok, bad = cp.parse_competitors(many)
    assert len(ok) == 10 and len(bad) == 5


def test_clean_profile_whitelists():
    d, bad = cp.clean_profile(["sa", "XX", "AE"], "weird", "noon.com", ["organic", "evil"], "g" * 2000)
    assert d["markets"] == ["SA", "AE"] and d["industry"] is None
    assert d["channels"] == ["organic"] and len(d["goals"]) == 1000


@pytest.fixture
def env():
    eng = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(eng)
    S = sessionmaker(bind=eng, autoflush=False, expire_on_commit=False)
    s = S()
    a = User(email="a@x.test", password_hash="x", plan="pro", is_active=True, email_confirmed=True)
    b = User(email="b@x.test", password_hash="x", plan="pro", is_active=True, email_confirmed=True)
    s.add_all([a, b]); s.flush()
    pa = Project(name="A", base_url="https://a.test", user_id=a.id)
    pb = Project(name="B", base_url="https://b.test", user_id=b.id)
    s.add_all([pa, pb]); s.commit()

    def _db():
        d = S()
        try:
            yield d
        finally:
            d.close()
    app.dependency_overrides[get_db] = _db
    yield s, a, b, pa, pb
    app.dependency_overrides.clear()


def _client(user):
    c = TestClient(app, follow_redirects=False)
    c.cookies.set("sa_session", auth._signer().dumps({"u": user.email}))
    return c


def test_save_view_timeline_and_isolation(env):
    s, a, b, pa, pb = env
    c = _client(a)
    r = c.post(f"/projects/{pa.id}/client", data={
        "markets": ["SA", "AE"], "industry": "coupons", "competitors": "noon.com\nbad entry",
        "channels": ["organic", "social"], "goals": "more SA traffic"})
    assert r.status_code == 303 and "saved=1" in r.headers["location"] and "bad=2" in r.headers["location"]
    prof = s.query(ClientProfile).filter_by(project_id=pa.id).one()
    assert prof.competitors == ["noon.com"] and prof.markets == ["SA", "AE"]
    page = c.get(f"/projects/{pa.id}/client")
    assert page.status_code == 200 and "noon.com" in page.text and "100%" in page.text
    assert s.query(ClientEvent).filter_by(project_id=pa.id, kind="profile_saved").count() == 1
    # another account can neither read nor write A's profile
    cb = _client(b)
    assert cb.get(f"/projects/{pa.id}/client").status_code == 303
    r = cb.post(f"/projects/{pa.id}/client", data={"industry": "food"})
    assert r.status_code == 303 and r.headers["location"].startswith("/?notice")
    assert s.query(ClientProfile).filter_by(project_id=pa.id).one().industry == "coupons"
    # anonymous is sent to login
    assert TestClient(app, follow_redirects=False).get(f"/projects/{pa.id}/client").headers["location"] == "/login"


def test_english_page_and_project_link(env):
    s, a, b, pa, pb = env
    c = _client(a)
    c.cookies.set("sa_lang", "en")
    assert "Client profile" in c.get(f"/projects/{pa.id}/client").text
    assert f"/projects/{pa.id}/client" in c.get(f"/projects/{pa.id}").text

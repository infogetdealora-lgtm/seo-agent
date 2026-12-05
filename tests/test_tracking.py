"""Tracking page: identifiers are validated, the live page is checked, and
status is stored per project (Ahmed, 2026-12-04)."""
import os

os.environ.setdefault("DATABASE_URL", "sqlite:////tmp/tracking_test.db")
os.environ.setdefault("SECRET_KEY", "test-secret-key")
from fastapi.testclient import TestClient  # noqa: E402

from app.main import app  # noqa: E402
from app.core import tracking  # noqa: E402

client = TestClient(app)


def _setup(email="trk@zuhoor.dev"):
    from app.db.models import Project
    from app.db.session import SessionLocal
    from app.web import auth

    db = SessionLocal()
    user = db.query(auth.User).filter_by(email=email).first()
    if not user:
        user = auth.create_user(db, email, "Passw0rd-trk", confirmed=True)
    proj = Project(user_id=user.id, name="trk", base_url="https://trk.test")
    db.add(proj)
    db.commit()
    db.refresh(proj)
    pid = proj.id
    db.close()
    return email, pid


def test_identifiers_are_validated():
    assert tracking.normalize_ga4(" g-ab12cd34 ") == "G-AB12CD34"
    assert tracking.normalize_ga4("UA-123") == ""
    assert tracking.normalize_tiktok(" dc8vc23c77ue3v3ajkk0 ") == "DC8VC23C77UE3V3AJKK0"
    assert tracking.normalize_tiktok("abc") == ""


def test_check_site_reports_what_is_really_on_the_page(monkeypatch):
    # the SSRF guard resolves DNS; a fake host never resolves, so bypass it here
    monkeypatch.setattr(tracking.checks, "safe_url", lambda url: True)
    html = ('<html><head><script src="https://www.googletagmanager.com/gtag/js?id=G-AB12CD34"></script>'
            '<script>!function(){ttq.load("DC8VC23C77UE3V3AJKK0")}();</script>'
            '<script src="https://analytics.tiktok.com/i18n/pixel/events.js"></script>'
            '<script>ttq.track("ViewContent",{content_id:"1"});gtag("event","conversion",{send_to:"G-AB12CD34"});</script></head></html>')

    class FakeClient:
        def get(self, url, follow_redirects=False):
            class R:
                status_code = 200
                text = html
                headers = {}
                is_redirect = False
                def json(self): return {}
            return R()

    got = tracking.check_site("https://trk.test", "G-AB12CD34", "DC8VC23C77UE3V3AJKK0",
                              client=FakeClient())
    assert got["ga4"] is True
    assert got["tiktok_id_found"] is True
    assert got["tiktok_script_found"] is True
    # event-level: the events the page sends are read out of the code
    assert got["events_tiktok"] == ["ViewContent"]
    assert got["events_ga4"] == ["conversion"]


def test_tracking_page_saves_and_checks(monkeypatch):
    email, pid = _setup()
    monkeypatch.setattr(tracking, "check_site",
                        lambda base, ga4="", tt="", client=None: {
                            "checked": True, "status": 200, "error": "",
                            "ga4": False, "tiktok_id_found": False,
                            "tiktok_script_found": True})
    client.post("/login", data={"email": email, "password": "Passw0rd-trk"})
    r = client.post(f"/projects/{pid}/tracking",
                    data={"ga4_id": "G-AB12CD34", "tiktok_id": "DC8VC23C77UE3V3AJKK0"},
                    follow_redirects=False)
    assert r.status_code == 303 and "notice=checked" in r.headers["location"]
    page = client.get(f"/projects/{pid}/tracking")
    assert page.status_code == 200
    assert "G-AB12CD34" in page.text
    assert "DC8VC23C77UE3V3AJKK0" in page.text
    # the check result is shown honestly: GA4 missing, TikTok script present
    assert "الكود غير موجود في الصفحة" in page.text
    assert "Tag Manager" in page.text


def test_tracking_page_rejects_a_bad_id():
    email, pid = _setup("trk2@zuhoor.dev")
    client.post("/login", data={"email": email, "password": "Passw0rd-trk"})
    r = client.post(f"/projects/{pid}/tracking", data={"ga4_id": "nope", "tiktok_id": ""},
                    follow_redirects=False)
    assert r.status_code == 303
    assert "notice=bad_ga4" in r.headers["location"]


def test_tracking_page_requires_login():
    email, pid = _setup("trk3@zuhoor.dev")
    client.cookies.clear()
    r = client.get(f"/projects/{pid}/tracking", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"].startswith("/login")


def test_ai_bots_page_shows_each_token_once_and_saves_choice():
    from app.core import ai_bots
    assert ai_bots.bot_description("GPTBot (OpenAI training)", "GPTBot") == "OpenAI training"
    assert ai_bots.bot_description("OAI-SearchBot", "OAI-SearchBot") == ""
    assert ai_bots.bot_description("CCBot (كومون كرول)", "CCBot") == "كومون كرول"
    email, pid = _setup("bots1@zuhoor.dev")
    client.post("/login", data={"email": email, "password": "Passw0rd-trk"})
    r = client.post(f"/projects/{pid}/robots", data={"block_gptbot": "on"})
    assert r.status_code == 200
    assert "GPTBot (GPTBot" not in r.text and "CCBot (CCBot" not in r.text
    assert "Disallow: /" in r.text
    r2 = client.get(f"/projects/{pid}/robots")
    assert "block_gptbot" in r2.text and "checked" in r2.text
    assert "Disallow: /" in r2.text      # the snippet comes from the saved choice after a reload

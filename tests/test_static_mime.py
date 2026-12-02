from fastapi.testclient import TestClient
from app.main import app
from pathlib import Path


def test_webp_served_as_image_webp():
    d = Path(__file__).resolve().parent.parent / "app" / "web" / "static"
    f = next(d.rglob("*.webp"), None)
    assert f is not None
    rel = f.relative_to(d).as_posix()
    r = TestClient(app).get("/static/" + rel)
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("image/webp")


def test_bad_project_urls_show_a_message(monkeypatch):
    from app.core import netguard
    import app.web.routes as r
    for bad, why in (("javascript:alert(1)", "invalid"), ("localhost", "invalid"),
                     ("ftp://example.com", "invalid"), ("", "invalid")):
        assert netguard.url_check(bad) == why
    monkeypatch.setattr(netguard, "_resolve", lambda h, p: (_ for _ in ()).throw(OSError()))
    assert netguard.url_check("https://nonexistent.example") == "unresolved"
    monkeypatch.setattr(netguard, "_resolve", lambda h, p: [(0, 0, 0, "", ("10.0.0.5", 0))])
    assert netguard.url_check("https://x.example") == "blocked"
    from app.i18n import t  # noqa

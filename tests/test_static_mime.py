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

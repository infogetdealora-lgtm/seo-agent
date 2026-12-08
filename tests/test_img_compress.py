"""Free image compression (و-36): local, one image at a time, capped by the plan."""
import io
import os

os.environ.setdefault("DATABASE_URL", "sqlite:////tmp/img_compress.db")
os.environ.setdefault("ENCRYPTION_KEY", "3rZ8kM0aWQ2yTn5vBc1xLp7dHs4jFg6uKe9oRi2tYq8=")
from PIL import Image  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.main import app  # noqa: E402
from app.web import auth, csrf  # noqa: E402

client = TestClient(app)


def _jpg(width=1600, height=1200):
    buf = io.BytesIO()
    im = Image.new("RGB", (width, height))
    px = im.load()
    for y in range(0, height, 5):
        for x in range(0, width, 5):
            px[x, y] = ((x * 37) % 256, (y * 53) % 256, ((x + y) * 29) % 256)
    im.save(buf, format="JPEG", quality=98)
    return buf.getvalue()


def _login(email):
    from app.db.session import SessionLocal
    db = SessionLocal()
    user = db.query(auth.User).filter_by(email=email).first()
    if not user:
        user = auth.create_user(db, email, "Passw0rd-img", confirmed=True)
    uid = user.id
    db.close()
    client.post("/login", data={"email": email, "password": "Passw0rd-img"})
    return uid


def _token():
    return csrf.token_from_source(client.cookies.get(csrf.SESSION_COOKIE))


def test_compressing_one_image_returns_a_smaller_file():
    _login("img1@zuhoor.dev")
    data = _jpg()
    r = client.post("/tools/compress",
                    files={"file": ("big.jpg", data, "image/jpeg")},
                    data={"csrf_token": _token()}, follow_redirects=False)
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("image/jpeg")
    assert len(r.content) < len(data)
    assert int(r.headers["x-original-bytes"]) == len(data)
    assert int(r.headers["x-compressed-bytes"]) == len(r.content)
    assert "attachment" in r.headers["content-disposition"]


def test_the_monthly_cap_is_the_free_plans_twenty():
    from app.core import plans
    from app.db.models import ImageCompress
    from app.db.session import SessionLocal
    from app.web.routes_tools import _month

    uid = _login("img2@zuhoor.dev")
    db = SessionLocal()
    user = db.query(auth.User).filter_by(id=uid).one()
    assert plans.plan_limits(user).get("img_compress") == 20
    for _ in range(20):
        db.add(ImageCompress(user_id=uid, month=_month(), in_bytes=1, out_bytes=1))
    db.commit()
    db.close()
    r = client.post("/tools/compress",
                    files={"file": ("small.jpg", _jpg(200, 200), "image/jpeg")},
                    data={"csrf_token": _token()}, follow_redirects=False)
    assert r.status_code == 303
    assert "r=limit" in r.headers["location"]


def test_status_reports_used_and_limit():
    _login("img3@zuhoor.dev")
    body = client.get("/tools/compress/status").json()
    assert body["limit"] == 20 and body["used"] == 0 and body["left"] == 20


def test_a_broken_file_is_refused_not_a_crash():
    _login("img4@zuhoor.dev")
    r = client.post("/tools/compress",
                    files={"file": ("x.jpg", b"not an image", "image/jpeg")},
                    data={"csrf_token": _token()}, follow_redirects=False)
    assert r.status_code == 303
    assert "r=bad" in r.headers["location"]


def test_the_page_shows_the_monthly_limit_in_words():
    _login("img5@zuhoor.dev")
    r = client.get("/tools/compress")
    assert r.status_code == 200
    assert "text/html" in r.headers["content-type"]
    body = r.text
    assert "ضغط الصور" in body          # the tool has a real page
    assert "20" in body                 # the free monthly limit is printed
    assert "من 500" not in body and "of 500" not in body  # never the paid cap

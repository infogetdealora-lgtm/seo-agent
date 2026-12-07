"""The keywords tab reaches every query, not the first hundred (2026-12-07).

Live, /keywords showed 100 rows of 489 with no pager, so two thirds of the
project's queries could not be reached on screen at all. The page size is a
project setting, the page prints the rows it is showing, and the volume pull
asks about the rows on screen instead of the project's top ten.
"""
import datetime as dt
import json
import os
import time

os.environ.setdefault("DATABASE_URL", "sqlite:////tmp/kw_pager.db")
os.environ.setdefault("ENCRYPTION_KEY", "3rZ8kM0aWQ2yTn5vBc1xLp7dHs4jFg6uKe9oRi2tYq8=")
from fastapi.testclient import TestClient  # noqa: E402

from app.main import app  # noqa: E402
from app.web import auth, csrf  # noqa: E402

client = TestClient(app)
TOTAL = 120


def _setup(email, n=TOTAL, page_size=None, with_bing=True):
    from app.core.crypto import encrypt_secret
    from app.core import projsettings
    from app.db.models import Connection, GscQuery, Project
    from app.db.session import SessionLocal

    db = SessionLocal()
    u = db.query(auth.User).filter_by(email=email).first()
    if not u:
        u = auth.create_user(db, email, "Passw0rd-pg", confirmed=True)
    # The free plan caps the query list at 5; these tests are about the pager,
    # not the plan, so the account is given room above TOTAL.
    u.feature_overrides = {"queries": 500}
    db.add(u)
    p = Project(user_id=u.id, name="pg", base_url="https://pg.test",
                default_language="ar", country="EG")
    db.add(p)
    db.commit()
    db.refresh(p)
    pid = p.id
    now = dt.datetime.utcnow()
    for i in range(n):
        db.add(GscQuery(project_id=pid, query=f"kw{i:03d}", page=f"https://pg.test/{i}",
                        clicks=1, impressions=1000 - i, position=12.0, date=now))
    if with_bing:
        db.add(Connection(project_id=pid, type="bing", status="active",
                          encrypted_credentials=encrypt_secret(
                              json.dumps({"api_key": "test-key"}))))
    db.commit()
    db.close()
    if page_size is not None:
        db = SessionLocal()
        projsettings.set_value(db, pid, "kw_page_size", str(page_size))
        db.close()
    client.post("/login", data={"email": email, "password": "Passw0rd-pg"})
    return pid


def _token():
    return csrf.token_from_source(client.cookies.get(csrf.SESSION_COOKIE))


def _shown(html):
    """The query names the table actually rendered, in order."""
    out = []
    for chunk in html.split('<bdi class="kw-q">')[1:]:
        out.append(chunk.split("</bdi>")[0])
    return out


def test_every_query_is_reachable_across_pages():
    pid = _setup("pg1@zuhoor.dev")
    seen = []
    for page in (1, 2, 3):
        rows = _shown(client.get(f"/projects/{pid}/keywords?f=all&page={page}").text)
        assert rows, f"page {page} rendered no rows"
        seen.extend(rows)
    assert len(seen) == TOTAL, f"expected every one of {TOTAL} queries, saw {len(seen)}"
    assert len(set(seen)) == TOTAL, "a query appeared on two pages"


def test_the_old_hundred_row_cut_is_gone():
    pid = _setup("pg2@zuhoor.dev")
    html = client.get(f"/projects/{pid}/keywords?f=all&page=1").text
    assert len(_shown(html)) == 50  # the default page size, not the old 100 cut


def test_the_page_size_comes_from_the_project_settings():
    pid = _setup("pg3@zuhoor.dev", page_size=10)
    html = client.get(f"/projects/{pid}/keywords?f=all").text
    assert len(_shown(html)) == 10
    assert "صفحة 1 من 12" in html


def test_the_page_says_which_rows_it_is_showing():
    pid = _setup("pg4@zuhoor.dev")
    html = client.get(f"/projects/{pid}/keywords?f=all&page=2").text
    assert "عرض 51–100 من 120" in html


def test_volume_pull_asks_about_the_rows_on_screen(monkeypatch):
    from app.web import routes_gsc

    pid = _setup("pg5@zuhoor.dev")
    calls = []

    def fake_sync(db, project_id, key, terms, country, language="ar"):
        calls.append(list(terms))
        return 0, 0

    monkeypatch.setattr(routes_gsc, "_kw_volume_sync", fake_sync)
    r = client.request("POST", f"/projects/{pid}/keywords/volume/page",
                       data={"f": "all", "page": "2", "csrf_token": _token()},
                       follow_redirects=False)
    assert r.status_code == 303
    assert "volpage=queued" in r.headers["location"]
    for _ in range(50):
        if calls:
            break
        time.sleep(0.05)
    assert calls, "the pull never ran"
    terms = calls[0]
    # Page 2 of a 120-query list ordered by impressions is kw050..kw099, and one
    # pull asks about the first `kw_volume_page_max` of them (25 by default).
    assert terms[0] == "kw050" and terms[-1] == "kw074", terms[:3] + terms[-3:]
    assert len(terms) == 25


def test_the_per_pull_ceiling_is_a_project_setting(monkeypatch):
    from app.core import projsettings
    from app.db.session import SessionLocal
    from app.web import routes_gsc

    pid = _setup("pg7@zuhoor.dev")
    db = SessionLocal()
    projsettings.set_value(db, pid, "kw_volume_page_max", "50")
    db.close()
    calls = []
    monkeypatch.setattr(routes_gsc, "_kw_volume_sync",
                        lambda db, project_id, key, terms, country, language="ar":
                        (calls.append(list(terms)), (0, 0))[1])
    r = client.request("POST", f"/projects/{pid}/keywords/volume/page",
                       data={"f": "all", "page": "2", "csrf_token": _token()},
                       follow_redirects=False)
    assert "volpage=queued" in r.headers["location"]
    for _ in range(50):
        if calls:
            break
        time.sleep(0.05)
    assert len(calls[0]) == 50 and calls[0][-1] == "kw099"


def test_the_volume_count_line_counts_the_visible_page():
    from app.db.models import KeywordVolume
    from app.db.session import SessionLocal

    pid = _setup("pg6@zuhoor.dev")
    db = SessionLocal()
    for term in ("kw000", "kw001"):
        db.add(KeywordVolume(project_id=pid, term=term, country="eg", language="ar",
                             week=dt.datetime(2026, 12, 4), impressions=10, broad=90,
                             source="Bing", fetched_at=dt.datetime.utcnow()))
    db.commit()
    db.close()
    html = client.get(f"/projects/{pid}/keywords?f=all").text
    assert "2 كلمة من 50" in html

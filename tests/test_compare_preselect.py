"""A query the keywords list calls near-page-one must preselect on /compare.

Live, /projects/20/compare?q=... landed on "— choose a query —". The keywords
list averages a query's position across its pages, while the compare
candidates are one per page and capped at 11-100, so a query whose pages all
sit outside that range was missing from the select: the "compare with the
leader" link on the keywords tab could not start a comparison at all.
"""
import datetime as dt
import os

os.environ.setdefault("DATABASE_URL", "sqlite:////tmp/compare_preselect.db")
os.environ.setdefault("ENCRYPTION_KEY", "3rZ8kM0aWQ2yTn5vBc1xLp7dHs4jFg6uKe9oRi2tYq8=")
from fastapi.testclient import TestClient  # noqa: E402

from app.main import app  # noqa: E402
from app.web import auth  # noqa: E402

client = TestClient(app)


def _setup(email):
    from app.db.models import GscQuery, Project
    from app.db.session import SessionLocal

    db = SessionLocal()
    u = db.query(auth.User).filter_by(email=email).first()
    if not u:
        u = auth.create_user(db, email, "Passw0rd-pg", confirmed=True)
    u.feature_overrides = {"queries": 500}
    db.add(u)
    p = Project(user_id=u.id, name="cmp", base_url="https://cmp.test",
                default_language="ar", country="EG")
    db.add(p)
    db.commit()
    db.refresh(p)
    pid = p.id
    now = dt.datetime.utcnow()
    # "kw gap": ten pages at 5.0 and one at 100.5. No single page is inside
    # 11-100, but the average is 13.7, so the keywords list calls it
    # near-page-one and links here with ?q=.
    for i in range(10):
        db.add(GscQuery(project_id=pid, query="kw gap", page=f"https://cmp.test/low{i}",
                        clicks=1, impressions=10, position=5.0, date=now))
    db.add(GscQuery(project_id=pid, query="kw gap", page="https://cmp.test/high",
                    clicks=1, impressions=10, position=100.5, date=now))
    # "kw in range" is an ordinary candidate, so the select is not empty.
    db.add(GscQuery(project_id=pid, query="kw in range", page="https://cmp.test/c",
                    clicks=1, impressions=900, position=14.0, date=now))
    # "kw no page": Search Console kept the query without a page at all.
    db.add(GscQuery(project_id=pid, query="kw no page", page="",
                    clicks=1, impressions=5, position=14.0, date=now))
    db.commit()
    db.close()
    client.post("/login", data={"email": email, "password": "Passw0rd-pg"})
    return pid


def test_a_named_query_outside_the_range_still_preselects():
    pid = _setup("cmp-preselect@test.local")
    html = client.get(f"/projects/{pid}/compare?q=kw+gap").text
    assert 'value="kw gap" selected' in html
    # The note says why the query is in the list at all.
    assert "خارج نطاق 11–100" in html


def test_the_best_page_of_that_query_is_the_one_offered():
    pid = _setup("cmp-preselect2@test.local")
    html = client.get(f"/projects/{pid}/compare?q=kw+gap").text
    # Position 5.0 is the query's best page, and that is what is offered.
    assert 'value="kw gap" selected>kw gap — المركز 5.0' in html


def test_a_query_stored_without_a_page_says_so_instead_of_nothing():
    pid = _setup("cmp-preselect3@test.local")
    html = client.get(f"/projects/{pid}/compare?q=kw+no+page").text
    assert "بدون رابط صفحة" in html
    assert 'value="kw no page"' not in html


def test_a_query_with_no_stored_rows_keeps_the_placeholder_and_does_not_500():
    pid = _setup("cmp-preselect4@test.local")
    page = client.get(f"/projects/{pid}/compare?q=not+in+gsc")
    assert page.status_code == 200
    assert "— اختر كلمة —" in page.text
    assert 'value="not in gsc"' not in page.text

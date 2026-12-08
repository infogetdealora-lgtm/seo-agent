"""The «وسّع» button on the keywords tab (item 81).

The idea list is a view of our own Search Console queries. Pressing «وسّع»
turns the ideas into tracked keywords, so a phrase people already typed stops
being a suggestion and becomes something the project measures. These tests pin
the two things that could go wrong: a term stored twice, and a term Google
already reported stored again as if it were new.
"""
import datetime as dt
import os

os.environ.setdefault("DATABASE_URL", "sqlite:////tmp/kw_expand_tracked.db")
os.environ.setdefault("ENCRYPTION_KEY", "3rZ8kM0aWQ2yTn5vBc1xLp7dHs4jFg6uKe9oRi2tYq8=")

from fastapi.testclient import TestClient  # noqa: E402

from app.main import app  # noqa: E402
from app.web import auth, csrf  # noqa: E402

client = TestClient(app)


def _setup(email):
    from app.db.models import GscQuery, Project
    from app.db.session import SessionLocal

    db = SessionLocal()
    u = db.query(auth.User).filter_by(email=email).first()
    if not u:
        u = auth.create_user(db, email, "Passw0rd-exp", confirmed=True)
    p = Project(user_id=u.id, name="exp", base_url="https://exp.test",
                default_language="ar", country="EG")
    db.add(p)
    db.commit()
    db.refresh(p)
    pid = p.id
    # "كود خصم" repeats across the queries, so it is both an idea and a query:
    # the button must not store it as a new keyword.
    for term, imps in (("كود خصم نمشي", 90), ("كود خصم نون", 40), ("كود خصم", 30)):
        db.add(GscQuery(project_id=pid, query=term, page="https://exp.test/",
                        clicks=1, impressions=imps, position=5.0,
                        date=dt.datetime.utcnow()))
    db.commit()
    db.close()
    client.post("/login", data={"email": email, "password": "Passw0rd-exp"})
    return pid


def _token():
    return csrf.token_from_source(client.cookies.get(csrf.SESSION_COOKIE))


def test_expand_stores_each_idea_once_and_skips_queries_google_reported():
    from app.db.models import ProjectKeyword
    from app.db.session import SessionLocal

    pid = _setup("expand1@test.dev")
    r = client.post(f"/projects/{pid}/keywords/expand",
                    data={"csrf_token": _token()}, follow_redirects=False)
    assert r.status_code == 303
    # The page reloads to the section that changed, or the press looks inert.
    assert r.headers["location"].endswith("#kw-ideas"), r.headers["location"]

    db = SessionLocal()
    terms = [x.term for x in db.query(ProjectKeyword).filter_by(project_id=pid).all()]
    db.close()
    assert terms, "no keyword was tracked"
    assert len(terms) == len(set(terms)), "a term was stored twice"
    assert "كود خصم" not in terms, "a query Google already reported was re-added"

    r2 = client.post(f"/projects/{pid}/keywords/expand",
                     data={"csrf_token": _token()}, follow_redirects=False)
    assert r2.status_code == 303
    db = SessionLocal()
    again = db.query(ProjectKeyword).filter_by(project_id=pid).count()
    db.close()
    assert again == len(terms), "a second press added the same terms again"


def test_the_tab_lists_the_tracked_keywords_with_the_idea_source():
    pid = _setup("expand2@test.dev")
    client.post(f"/projects/{pid}/keywords/expand",
                data={"csrf_token": _token()}, follow_redirects=False)
    html = client.get(f"/projects/{pid}/keywords?f=all").text
    assert "كلمات متابعة من الأفكار" in html
    assert "/keywords/expand/volume" in html
    # The count is on the page twice: next to the button, and in the summary
    # line the reader sees without scrolling to the section.
    assert "كلمات متابعة حاليًا" in html
    assert 'href="#kw-ideas"' in html


def test_expand_needs_a_session():
    r = client.post("/projects/1/keywords/expand", follow_redirects=False)
    assert r.status_code in (303, 401, 403)

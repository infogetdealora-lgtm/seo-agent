"""Every project screen reads that project's own crawl, not the newest one.

Fathi, 2026-12-07 (N7): /projects/21/dashboard and /projects/20/dashboard showed
the same severity numbers and the same 23/100, while each project's issues page
showed its own. Cause: the "latest done run" subquery in _page_context used
.correlate(None), so it kept its own `projects` table and answered "the newest
done run of any project". The project page, the dashboard and the overview all
read that value.
"""
import os

os.environ.setdefault("DATABASE_URL", "sqlite:////tmp/page_scope_test.db")
os.environ.setdefault("SECRET_KEY", "test-secret-key")

from fastapi.testclient import TestClient  # noqa: E402

from app.main import app  # noqa: E402

client = TestClient(app)


def _user(email="scope@zuhoor.dev"):
    from app.db.session import SessionLocal
    from app.web import auth

    db = SessionLocal()
    user = db.query(auth.User).filter_by(email=email).first()
    if not user:
        user = auth.create_user(db, email, "Passw0rd-scope", confirmed=True)
    db.close()
    return user.id


def _project(user_id, name, sevs, done=True):
    """A project with one crawl run and `sevs` issues, e.g. {"high": 2}."""
    from app.db.models import CrawlRun, Issue, Project
    from app.db.session import SessionLocal

    db = SessionLocal()
    proj = Project(user_id=user_id, name=name, base_url=f"https://{name}.test")
    db.add(proj)
    db.commit()
    db.refresh(proj)
    run = CrawlRun(project_id=proj.id, status="done" if done else "running",
                   pages_count=10)
    db.add(run)
    db.commit()
    db.refresh(run)
    for sev, n in sevs.items():
        for _ in range(n):
            db.add(Issue(crawl_run_id=run.id, check_id="title_missing", severity=sev,
                         details={"url": f"https://{name}.test/p"}))
    db.commit()
    pid, rid = proj.id, run.id
    db.close()
    return pid, rid


def _login(email="scope@zuhoor.dev"):
    r = client.post("/login", data={"email": email, "password": "Passw0rd-scope"},
                    follow_redirects=False)
    assert r.status_code in (302, 303), r.status_code


def _sev_numbers(body):
    """The dashboard card's per-severity counts, in the order they render."""
    import re
    return {m.group(1): int(m.group(2)) for m in
            re.finditer(r'class="part sev-(critical|high|medium|low)">[^<]*<b>(\d+)</b>', body)}


def test_two_projects_read_their_own_crawl():
    uid = _user()
    # A's run is the older one, B's the newer: the old bug showed B's numbers on A.
    a_id, a_run = _project(uid, "scopeproj-a", {"high": 2, "low": 3})
    b_id, b_run = _project(uid, "scopeproj-b", {"high": 5, "medium": 1})
    _login()

    body_a = client.get(f"/projects/{a_id}/dashboard").text
    body_b = client.get(f"/projects/{b_id}/dashboard").text
    sev_a, sev_b = _sev_numbers(body_a), _sev_numbers(body_b)
    assert sev_a == {"high": 2, "low": 3}, sev_a
    assert sev_b == {"high": 5, "medium": 1}, sev_b

    # the project page reads the same run: its counter is the project's own
    assert client.get(f"/projects/{a_id}").status_code == 200


def test_newest_run_of_another_project_does_not_leak_in():
    from app.db.models import CrawlRun, Issue
    from app.db.session import SessionLocal

    uid = _user("scope2@zuhoor.dev")
    mine, mine_run = _project(uid, "scopeproj-mine", {"high": 1})
    theirs, _ = _project(uid, "scopeproj-theirs", {"critical": 9})
    # a run created after both, on the other project, with a very different shape
    db = SessionLocal()
    newer = CrawlRun(project_id=theirs, status="done", pages_count=10)
    db.add(newer)
    db.commit()
    for _ in range(4):
        db.add(Issue(crawl_run_id=newer.id, check_id="h1_missing", severity="medium",
                     details={"url": "https://scopeproj-theirs.test/x"}))
    db.commit()
    db.close()
    _login("scope2@zuhoor.dev")
    body = client.get(f"/projects/{mine}/dashboard").text
    assert _sev_numbers(body) == {"high": 1}, _sev_numbers(body)


def test_both_subqueries_are_tied_to_this_project():
    """The compiled statement, not just its result: no uncorrelated FROM."""
    from sqlalchemy.dialects import postgresql

    from app.web.routes import _page_context_query

    for with_counts in (False, True):
        sql = str(_page_context_query("a@b.c", 21, True, with_counts).compile(
            dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True}))
        assert "FROM crawl_runs, projects" not in sql, sql
        assert "FROM issues, crawl_runs" not in sql, sql
        assert "crawl_runs.project_id = projects.id" in sql
        if with_counts:
            assert "issues.crawl_run_id = crawl_runs.id" in sql


def test_status_poll_watches_this_projects_run():
    """The poll answers for the project in the URL, not the newest run anywhere."""
    from app.db.models import CrawlRun
    from app.db.session import SessionLocal

    uid = _user("scope3@zuhoor.dev")
    watching, watching_run = _project(uid, "scopeproj-watching", {"high": 1}, done=False)
    # a newer run of another project of the same account, also running: with an
    # uncorrelated subquery this is the row the poll answered with
    _, other_run = _project(uid, "scopeproj-other", {"critical": 2}, done=False)
    assert other_run > watching_run
    db = SessionLocal()
    import datetime as _dt
    for rid in (watching_run, other_run):
        db.query(CrawlRun).filter_by(id=rid).update(
            {"last_activity_at": _dt.datetime.utcnow()})
    db.commit()
    db.close()
    _login("scope3@zuhoor.dev")
    out = client.get(f"/projects/{watching}/status").json()
    assert out["run_id"] == watching_run, out
    assert out["status"] == "running", out


def test_dashboard_card_counts_the_same_bands_as_the_issues_page():
    """N5: rows stored as "info" belong in «منخفضة» on the card too.

    The issues page bands severity as high=critical+high, medium, low=low+info;
    the card printed only the raw severities, so 120 info rows went missing and
    the two screens disagreed (10058 against 10178).
    """
    import re

    uid = _user("scope4@zuhoor.dev")
    pid, rid = _project(uid, "scopeproj-bands", {"high": 2, "low": 3, "info": 4})
    _login("scope4@zuhoor.dev")

    body = client.get(f"/projects/{pid}/dashboard").text
    card = {m.group(1): int(m.group(2)) for m in
            re.finditer(r'class="part sev-(critical|high|medium|low)">[^<]*<b>(\d+)</b>', body)}
    assert card == {"high": 2, "low": 7}, card

    issues = client.get(f"/projects/{pid}/issues").text
    totals = {m.group(1): int(m.group(2)) for m in
              re.finditer(r'>(الكل|عالية|متوسطة|منخفضة)\s*<[^>]*>?\s*(\d+)<', issues)}
    assert totals.get("منخفضة") == 7, (totals, issues[:400])

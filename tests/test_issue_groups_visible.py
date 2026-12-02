"""Kareem 2026-12-02: free plan (small row cap) must still show at least one
visible row in EVERY issue group on the real project page (TestClient)."""
import datetime as dt
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.db.models import Base, User, Project, CrawlRun, Issue
from app.db.session import get_db
from app.main import app
from app.web import auth


def test_free_plan_every_group_has_visible_row():
    eng = create_engine("sqlite://", connect_args={"check_same_thread": False},
                        poolclass=StaticPool)
    Base.metadata.create_all(eng)
    Session = sessionmaker(bind=eng, autoflush=False, expire_on_commit=False)
    s = Session()
    u = User(email="free@x.test", password_hash="x", plan="free",
             is_active=True, email_confirmed=True)
    s.add(u); s.commit()
    p = Project(name="p", base_url="https://a.test", user_id=u.id)
    s.add(p); s.commit()
    run = CrawlRun(project_id=p.id, status="done",
                   finished_at=dt.datetime.utcnow())
    s.add(run); s.commit()
    for g in range(15):                      # 15 groups, 4 issues each
        for i in range(4):
            s.add(Issue(crawl_run_id=run.id, check_id=f"chk_{g:02d}",
                        severity=("high", "medium", "low")[g % 3],
                        details={"url": f"https://a.test/g{g}/p{i}"}))
    s.commit()

    def _db():
        d = Session()
        try:
            yield d
        finally:
            d.close()
    app.dependency_overrides[get_db] = _db
    try:
        client = TestClient(app)
        client.cookies.set("sa_session", auth._signer().dumps({"u": u.email}))
        r = client.get(f"/projects/{p.id}")
        assert r.status_code == 200
        html = r.text
        groups = html.split('<details class="card issue-group">')[1:]
        assert len(groups) == 15
        for grp in groups:
            assert "url-cell" in grp, "group rendered with no visible row"
    finally:
        app.dependency_overrides.clear()

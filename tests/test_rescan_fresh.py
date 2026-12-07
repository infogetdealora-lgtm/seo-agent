"""«إعادة الفحص من البداية» — the project-level button that starts at zero.

A plain new scan still inherits `audit_resume_from` from the run before it, so
the audit skips the checks that were already done and the progress jumps to the
end instead of climbing from 0% (Ahmed, 2026-12-05 kept that on purpose for
ordinary rescans). The fresh button drops every saved checkpoint first.
"""
import os

os.environ.setdefault("DATABASE_URL", "sqlite:////tmp/rescan_fresh.db")
os.environ.setdefault("SECRET_KEY", "test-secret-key")
from fastapi.testclient import TestClient  # noqa: E402

from app.main import app  # noqa: E402
from app.web import auth, csrf  # noqa: E402

client = TestClient(app)


def _setup(email):
    from app.db.models import CrawlRun, Project
    from app.db.session import SessionLocal

    db = SessionLocal()
    u = db.query(auth.User).filter_by(email=email).first()
    if not u:
        u = auth.create_user(db, email, "Passw0rd-fresh", confirmed=True)
    p = Project(user_id=u.id, name="fresh", base_url="https://fresh.test")
    db.add(p)
    db.commit()
    db.refresh(p)
    pid = p.id
    run = CrawlRun(project_id=pid, status="done", pages_count=25,
                   audit_resume_from=7, frontier=["https://fresh.test/a"],
                   live_checks='{"checks": [{"id": "c1", "state": "done"}]}')
    db.add(run)
    db.commit()
    db.refresh(run)
    rid = run.id
    db.close()
    client.post("/login", data={"email": email, "password": "Passw0rd-fresh"})
    return pid, rid


def _token():
    return csrf.token_from_source(client.cookies.get(csrf.SESSION_COOKIE))


def _patch_launcher(monkeypatch):
    calls = []
    import app.core.crawler.job as job
    monkeypatch.setattr(job, "launch_crawl_thread",
                        lambda pid, cap, resume_id=None: calls.append((pid, resume_id)))
    return calls


def test_fresh_scan_drops_every_saved_checkpoint(monkeypatch):
    from app.db.models import CrawlRun
    from app.db.session import SessionLocal

    pid, rid = _setup("fresh1@zuhoor.dev")
    calls = _patch_launcher(monkeypatch)
    r = client.request("POST", f"/projects/{pid}/crawl?fresh=1",
                       data={"csrf_token": _token()}, follow_redirects=False)
    assert r.status_code == 303
    assert f"/projects/{pid}" in r.headers["location"]
    assert calls and calls[0][1] is None  # never resumes the old run
    db = SessionLocal()
    old = db.get(CrawlRun, rid)
    assert old.audit_resume_from is None
    assert old.frontier is None
    assert old.live_checks is None
    db.close()


def test_plain_new_scan_still_inherits_the_audit_checkpoint(monkeypatch):
    from app.db.models import CrawlRun
    from app.db.session import SessionLocal

    pid, rid = _setup("fresh2@zuhoor.dev")
    calls = _patch_launcher(monkeypatch)
    r = client.request("POST", f"/projects/{pid}/crawl",
                       data={"csrf_token": _token()}, follow_redirects=False)
    assert r.status_code == 303
    assert calls and calls[0][1] is None
    db = SessionLocal()
    old = db.get(CrawlRun, rid)
    assert str(old.audit_resume_from) == "7"
    db.close()

"""A one-viewport browser phase says so in the report, not only in the log.

Item 88: on a big crawl the visual phase may only have room for one viewport
(390x844). A report that stays silent about it reads as full visual coverage,
and the client report is what a person shows to a customer.
"""
import os

os.environ.setdefault("DATABASE_URL", "sqlite:////tmp/vp_report_test.db")
os.environ.setdefault("SECRET_KEY", "test-secret-key")

from app.core.visual import runner as R  # noqa: E402


def _fake_child(monkeypatch, room_mb=346.8, viewports="390x844"):
    seen = {}

    class _Proc:
        returncode = 0
        stdout = '{"ok": true, "measured": true, "issues": []}'
        stderr = ""

    def fake_run(cmd, **kw):
        import json
        seen.update(json.loads(kw.get("input") or "{}"))
        return _Proc()

    from app.core import memlog as M
    monkeypatch.setattr(M, "guard_cap", lambda d: float(d))
    monkeypatch.setattr(M, "limit_mb", lambda: 512.0)
    monkeypatch.setattr(M, "current_mb", lambda: room_mb)
    monkeypatch.setattr(M, "trim", lambda: room_mb)
    monkeypatch.setattr("subprocess.run", fake_run)
    return seen


def test_the_child_call_reports_the_viewports_it_used(monkeypatch):
    seen = _fake_child(monkeypatch)
    used = {}
    pages = [type("P", (), {"id": 1, "url": "https://t.test/"})]
    R.run_visual_isolated(pages, settings=None, max_pages=1, max_seconds=20, used=used)
    assert seen["viewports"] == "390x844"
    assert used["viewports"] == "390x844"


def test_the_report_carries_the_sentence_for_one_viewport():
    from app.core.reports.report import build_report

    class Run:
        started_at = None
        pages_count = 12
        visual_viewports = "390x844"
        error = None
        id = 1

    class Project:
        name = "t"
        base_url = "https://t.test"

    html = build_report(Project(), Run(), [], {"new": [], "fixed": [],
                                               "new_neardup": 0, "fixed_neardup": 0},
                        lang="ar")
    assert "390x844" in html
    assert "عرض واحد" in html


def test_a_three_viewport_report_says_nothing_extra():
    from app.core.reports.report import build_report

    class Run:
        started_at = None
        pages_count = 12
        visual_viewports = "1440x900,390x844,320x568"
        error = None
        id = 1

    class Project:
        name = "t"
        base_url = "https://t.test"

    html = build_report(Project(), Run(), [], {"new": [], "fixed": [],
                                               "new_neardup": 0, "fixed_neardup": 0},
                        lang="ar")
    assert "عرض واحد" not in html


def test_the_project_page_says_it_too():
    from fastapi.testclient import TestClient
    from app.main import app

    client = TestClient(app)
    from app.db.models import CrawlRun, Project
    from app.db.session import SessionLocal
    from app.web import auth

    db = SessionLocal()
    email = "vp-page@zuhoor.dev"
    user = db.query(auth.User).filter_by(email=email).first()
    if not user:
        user = auth.create_user(db, email, "Passw0rd-vp", confirmed=True)
    proj = Project(user_id=user.id, name="vp", base_url="https://vp.test")
    db.add(proj)
    db.commit()
    db.refresh(proj)
    run = CrawlRun(project_id=proj.id, status="done", pages_count=40,
                   visual_viewports="390x844")
    db.add(run)
    db.commit()
    pid = proj.id
    db.close()
    client.post("/login", data={"email": email, "password": "Passw0rd-vp"})
    body = client.get(f"/projects/{pid}").text
    assert "390x844" in body and "عرض واحد" in body

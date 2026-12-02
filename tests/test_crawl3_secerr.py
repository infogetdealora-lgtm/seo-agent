"""BUG-CRAWL3 (dead DB connection during audit) and BUG-SEC-ERR (no raw errors)."""
import pytest
from sqlalchemy import create_engine
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import sessionmaker

from app.db.session import Base
from app.db.models import Project, Page, Issue, CrawlRun
from app.core.audit import runner
from app.core.audit.base import Check, REGISTRY
from app.core.errors import safe_error, GENERIC


@pytest.fixture
def db():
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    s = sessionmaker(bind=engine, expire_on_commit=False)()
    yield s
    s.close()


def _run(db):
    p = Project(name="t", base_url="https://x.test")
    db.add(p); db.flush()
    r = CrawlRun(project_id=p.id, status="running")
    db.add(r); db.commit()
    return r


def test_audit_survives_dead_connection_on_issue_write(db, monkeypatch):
    run = _run(db)
    monkeypatch.setattr(runner, "REGISTRY", {"c": Check(
        "c", "low", "", "", "", "", "", "",
        run=lambda ctx: [{"check_id": "c", "severity": "low", "details": {"url": "u"}}])})
    real_commit = db.commit
    state = {"n": 0}

    def flaky():
        state["n"] += 1
        if state["n"] == 2:  # 1st = release before probe, 2nd = issue write
            raise OperationalError("INSERT INTO issues", {}, Exception("SSL connection closed"))
        return real_commit()
    monkeypatch.setattr(db, "commit", flaky)
    n = runner.run_audit(db, run, "https://x.test")
    assert n == 1
    assert db.query(Issue).filter_by(crawl_run_id=run.id).count() == 1  # not lost, not duplicated


def test_safe_error_hides_sql(caplog):
    e = OperationalError("INSERT INTO issues (crawl_run_id, secret_col) VALUES (?)", {}, Exception("boom"))
    with caplog.at_level("ERROR"):
        out = safe_error(e, "test")
    assert out == GENERIC and "issues" not in out and "secret_col" not in out
    assert "secret_col" in caplog.text  # full detail only in the log


def test_project_page_never_renders_raw_run_error():
    from pathlib import Path
    t = Path("app/web/templates/project.html").read_text()
    assert "run.error or ''" not in t and "pagespeed.error }}" not in t

"""A verdict must never be written over a run whose thread is alive, and a
failure must never be silent (Fathi, 2026-12-05).

The screen said "interrupted by a server restart" while a 1000-page crawl was
running, the audit never started, and nothing appeared in the logs or in
/admin/debug-errors: the verdict came from the watchdog, and the audit gate
keyed on the row's status instead of the crawl's own outcome.
"""
import datetime as dt
import inspect

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.heartbeat import run_heartbeat, is_live
from app.core.crawler import weekly, crawl, job
from app.web import routes
from app.db.models import Base, Project, CrawlRun, User


def make_sf():
    eng = create_engine("sqlite://", connect_args={"check_same_thread": False},
                        poolclass=StaticPool)
    Base.metadata.create_all(eng)
    return sessionmaker(bind=eng)


def add_run(sf, idle_min=15, email="v@x.test"):
    s = sf()
    u = User(email=email, password_hash="x", is_active=True, email_confirmed=True)
    s.add(u); s.commit()
    p = Project(name="p", base_url="https://a.test", user_id=u.id)
    s.add(p); s.commit()
    now = dt.datetime.utcnow()
    r = CrawlRun(project_id=p.id, status="running",
                 started_at=now - dt.timedelta(hours=1),
                 last_activity_at=now - dt.timedelta(minutes=idle_min))
    s.add(r); s.commit(); rid = r.id; s.close()
    return rid


def test_the_watchdog_leaves_a_live_thread_alone():
    sf = make_sf()
    rid = add_run(sf)
    s = sf()
    with run_heartbeat(rid):
        assert is_live(rid) is True
        assert weekly.fail_stalled_runs(s) == 0
        assert s.query(CrawlRun).get(rid).status == "running"
    # once the thread is gone the watchdog does its job
    assert is_live(rid) is False
    assert weekly.fail_stalled_runs(s) == 1
    s.close()


def test_close_dead_runs_leaves_a_live_thread_alone():
    sf = make_sf()
    rid = add_run(sf)
    s = sf()
    with run_heartbeat(rid):
        assert crawl.close_dead_runs(s, s.query(CrawlRun).get(rid).project_id) == 0
        assert s.query(CrawlRun).get(rid).status == "running"
    s.close()


def test_status_reports_the_run_and_why_it_ended():
    src = inspect.getsource(routes.crawl_status)
    assert '"run_id": run.id' in src
    assert '"error": run.error' in src
    assert "CrawlRun.error" in src


def test_the_audit_gate_uses_the_crawl_outcome_not_the_row_status():
    src = inspect.getsource(job.run_crawl_job)
    assert '_crawl_outcome' in src
    assert "re-asserted running" in src


def test_the_crawl_hands_its_verdict_to_the_caller():
    src = inspect.getsource(crawl._run_crawl_inner)
    assert "run._crawl_outcome = outcome" in src


def test_a_failed_verdict_is_logged():
    src = inspect.getsource(crawl._finalize_run)
    assert 'log.warning("run %s -> failed' in src

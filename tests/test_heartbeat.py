"""15s run heartbeat bounded by progress; watchdog fails after 2 min silence."""
import datetime as dt
import time

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.core import heartbeat as hb
from app.core.crawler import weekly
from app.db.models import Base, Project, CrawlRun, User


def _sf(monkeypatch):
    eng = create_engine("sqlite://", connect_args={"check_same_thread": False},
                        poolclass=StaticPool)
    Base.metadata.create_all(eng)
    sf = sessionmaker(bind=eng)
    import app.db.session as sess
    monkeypatch.setattr(sess, "SessionLocal", sf)
    s = sf()
    u = User(email="h@x.test", password_hash="x", is_active=True, email_confirmed=True)
    s.add(u); s.commit()
    p = Project(name="p", base_url="https://a.test", user_id=u.id)
    s.add(p); s.commit()
    old = dt.datetime.utcnow() - dt.timedelta(minutes=30)
    r = CrawlRun(project_id=p.id, status="running", started_at=old, last_activity_at=old)
    s.add(r); s.commit()
    rid = r.id
    s.close()
    return sf, rid


def _last(sf, rid):
    s = sf()
    try:
        return s.get(CrawlRun, rid).last_activity_at
    finally:
        s.close()


def test_constants():
    assert hb.HEARTBEAT_SECONDS == 15
    assert weekly.STALLED_MINUTES == 2


def test_beats_while_progressing(monkeypatch):
    sf, rid = _sf(monkeypatch)
    before = _last(sf, rid)
    with hb.run_heartbeat(rid, interval=0.1, hang_cap=5):
        time.sleep(0.5)
    assert _last(sf, rid) > before


def test_hung_worker_stops_beating(monkeypatch):
    sf, rid = _sf(monkeypatch)
    before = _last(sf, rid)
    with hb.run_heartbeat(rid, interval=0.1, hang_cap=0.2):
        time.sleep(0.4)          # let the cap lapse, no progress() calls
        mid = _last(sf, rid)
        time.sleep(0.4)
        assert _last(sf, rid) == mid  # silent after the cap
    s = sf()
    assert weekly.fail_stalled_runs(s, max_idle_minutes=0) in (0, 1)
    s.close()


def test_watchdog_fails_quiet_run_after_two_minutes(monkeypatch):
    sf, rid = _sf(monkeypatch)
    s = sf()
    assert weekly.fail_stalled_runs(s) == 1
    run = s.get(CrawlRun, rid)
    assert run.status == "failed" and run.error == "__interrupted__"
    s.close()


def test_watchdog_spares_run_with_fresh_beat(monkeypatch):
    sf, rid = _sf(monkeypatch)
    s = sf()
    s.get(CrawlRun, rid).last_activity_at = dt.datetime.utcnow() - dt.timedelta(seconds=90)
    s.commit()
    assert weekly.fail_stalled_runs(s) == 0
    s.close()


def test_beat_does_not_touch_finished_run(monkeypatch):
    sf, rid = _sf(monkeypatch)
    s = sf()
    r = s.get(CrawlRun, rid); r.status = "failed"; s.commit()
    before = r.last_activity_at
    s.close()
    hb._beat_once(rid)
    assert _last(sf, rid) == before

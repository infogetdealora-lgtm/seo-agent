"""Kareem's stall-hardening (2026-12-02): bounded DNS in the SSRF guard,
watchdog for quiet-heartbeat runs, probe total budget + heartbeat."""
import datetime as dt
import time

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.db.models import Base, Project, CrawlRun, User
from app.core import netguard
from app.core.crawler import weekly
from app.core.audit import linkprobe


def test_safe_url_dns_resolution_is_bounded(monkeypatch):
    monkeypatch.setattr(netguard, "DNS_TIMEOUT_S", 0.3)
    def hanging(host, port, proto=None):
        time.sleep(3)
        return []
    monkeypatch.setattr(netguard.socket, "getaddrinfo", hanging)
    t0 = time.monotonic()
    assert netguard.safe_url("https://hanging-dns.example/") is False
    assert time.monotonic() - t0 < 2.0


def make_sf():
    eng = create_engine("sqlite://", connect_args={"check_same_thread": False},
                        poolclass=StaticPool)
    Base.metadata.create_all(eng)
    return sessionmaker(bind=eng)


def add_run(sf, status="running", idle_min=15, started_hours=1, email="w@x.test"):
    s = sf()
    u = User(email=email, password_hash="x", is_active=True,
             email_confirmed=True)
    s.add(u); s.commit()
    p = Project(name="p", base_url="https://a.test", user_id=u.id)
    s.add(p); s.commit()
    now = dt.datetime.utcnow()
    r = CrawlRun(project_id=p.id, status=status,
                 started_at=now - dt.timedelta(hours=started_hours),
                 last_activity_at=now - dt.timedelta(minutes=idle_min))
    s.add(r); s.commit(); rid = r.id; s.close()
    return rid


def test_watchdog_fails_quiet_run():
    sf = make_sf()
    rid = add_run(sf, idle_min=15)
    s = sf()
    assert weekly.fail_stalled_runs(s) == 1
    r = s.query(CrawlRun).get(rid)
    assert r.status == "failed" and r.error == "__interrupted__"
    assert r.finished_at is not None
    s.close()


def test_watchdog_keeps_fresh_run_and_done_runs():
    sf = make_sf()
    fresh = add_run(sf, idle_min=1)
    done = add_run(sf, status="done", idle_min=300, email="w2@x.test")
    s = sf()
    assert weekly.fail_stalled_runs(s) == 0
    assert s.query(CrawlRun).get(fresh).status == "running"
    assert s.query(CrawlRun).get(done).status == "done"
    s.close()


def test_watchdog_falls_back_to_started_at_for_legacy_rows():
    sf = make_sf()
    rid = add_run(sf, idle_min=0)
    s = sf()
    r = s.query(CrawlRun).get(rid)
    r.last_activity_at = None
    r.started_at = dt.datetime.utcnow() - dt.timedelta(minutes=30)
    s.commit(); s.close()
    s = sf()
    assert weekly.fail_stalled_runs(s) == 1
    assert s.query(CrawlRun).get(rid).status == "failed"
    s.close()


def test_probe_total_budget_and_heartbeat(monkeypatch):
    # probe_targets imports safe_url lazily from netguard: patch it there
    monkeypatch.setattr(netguard, "safe_url", lambda u: False)  # no network
    monkeypatch.setattr(linkprobe.time, "sleep", lambda s: None)
    clock = [1000.0]
    def fake_monotonic():
        clock[0] += 1.0
        return clock[0]
    monkeypatch.setattr(linkprobe.time, "monotonic", fake_monotonic)
    calls = []
    res = linkprobe.probe_targets(
        ["https://a.test/1", "https://a.test/2", "https://a.test/3"],
        interval=5.0, heartbeat=lambda: calls.append(1), max_seconds=1.5)
    assert calls == [1]                       # heartbeat after the one probed
    assert res["__skipped__"] == 2            # budget stopped the rest


def test_finalize_never_overwrites_watchdog_verdict():
    from app.core.crawler.crawl import _finalize_run
    sf = make_sf()
    rid = add_run(sf, idle_min=2)
    s = sf()
    # watchdog closes the row first
    s.query(CrawlRun).filter_by(id=rid).update(
        {"status": "failed", "error": "__interrupted__"})
    s.commit()
    # the stalled thread wakes believing it finished fine
    run = s.query(CrawlRun).get(rid)
    assert _finalize_run(s, run, "done") is False
    assert run.status == "failed"
    assert run.error == "__interrupted__"
    s.close()


def test_finalize_lands_on_running_row():
    from app.core.crawler.crawl import _finalize_run
    sf = make_sf()
    rid = add_run(sf, idle_min=2)
    s = sf()
    run = s.query(CrawlRun).get(rid)
    assert _finalize_run(s, run, "done") is True
    assert s.query(CrawlRun).get(rid).status == "done"
    s.close()

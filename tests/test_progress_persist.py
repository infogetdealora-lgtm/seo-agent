"""Progress survives the process: the scan may run in the worker, the screen
is served by the API, and a blank bar over a live scan is the bug this fixes."""
import json

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.core import progress as pg
from app.db.models import Base, CrawlRun


@pytest.fixture()
def db(monkeypatch):
    # StaticPool: the writer runs on another thread, and an in-memory sqlite is
    # per-connection, so a plain pool would hand it an empty database.
    eng = create_engine("sqlite://", connect_args={"check_same_thread": False},
                        poolclass=StaticPool)
    Base.metadata.create_all(eng)
    factory = sessionmaker(bind=eng)
    s = factory()
    s.add(CrawlRun(id=99, project_id=23, status="running"))
    s.commit()
    import app.db.session as dbs
    monkeypatch.setattr(dbs, "SessionLocal", factory)
    # Worker mode is the case this exists for: the row is the shared source.
    from app.config import get_settings
    monkeypatch.setattr(get_settings(), "crawl_runner", "worker", raising=False)
    # The live store is module-global by design; a test must start empty.
    pg.clear_run(99)
    pg.clear(99)
    yield s
    s.close()


def test_a_check_done_is_readable_after_memory_is_emptied(db):
    pg.init_run(99, [("c1", "فحص أول", "check one"), ("c2", "فحص تاني", "check two")])
    pg.check_done(99, "c1", n=3)
    pg.flush()                    # the write is asynchronous by design
    assert pg.snapshot(99)["checks_done"] == 1

    pg.clear_run(99)              # what a different process starts with
    pg.clear(99)
    snap = pg.snapshot(99)        # must come back from the run row
    assert snap is not None
    assert snap["checks_done"] == 1
    assert [c["id"] for c in snap["checks"]] == ["c1", "c2"]


def test_the_row_carries_the_state_in_the_same_shape_the_runner_writes(db):
    pg.init_run(99, [("c1", "فحص أول", "check one")])
    pg.check_done(99, "c1")
    pg.finish(99)
    pg.flush()
    db.expire_all()
    row = db.get(CrawlRun, 99)
    blob = json.loads(row.live_checks)
    assert blob["stage"] == "done"
    assert blob["checks"][0]["state"] == pg.DONE
    assert blob["checks_total"] == 1


def test_the_link_phase_survives_too(db):
    pg.init_run(99, [("c1", "فحص أول", "check one")])
    pg.set_links(99, 40, 155)
    pg.flush()
    pg.clear(99)
    assert pg.get(99)["total"] == 155


def test_nothing_persisted_reads_as_nothing_not_as_zero(db):
    pg.clear_run(99)
    pg.clear(99)
    assert pg.snapshot(99) is None

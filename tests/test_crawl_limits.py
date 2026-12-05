"""Per-project crawl limits (Ahmed, 2026-12-05): the page cap and the time
budget are settings — ENV defaults plus a per-project override — so a big
site gets more pages and a support test gets a 5-second budget without a
deploy."""
import os
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.db.models import Base, Project, User
from app.core import projsettings
from app.core.crawler.cap import crawl_cap, time_budget, HARD_MAX_PAGES
from app.config import get_settings


@pytest.fixture()
def db():
    eng = create_engine("sqlite://", connect_args={"check_same_thread": False},
                        poolclass=StaticPool)
    Base.metadata.create_all(eng)
    s = sessionmaker(bind=eng)()
    yield s
    s.close()


def _project(db, admin=False):
    u = User(email="a@x.test", password_hash="x", is_active=True,
             email_confirmed=True, is_admin=admin)
    db.add(u); db.commit()
    p = Project(name="p", base_url="https://a.test", user_id=u.id)
    db.add(p); db.commit()
    return u, p


def test_env_default_cap_and_budget(db):
    u, p = _project(db)
    s = get_settings()
    assert crawl_cap(db, u, p) == min(s.max_crawl_pages, 25)  # free plan lowers it
    assert time_budget(db, p) == s.crawl_time_budget_s


def test_project_override_raises_the_cap(db):
    u, p = _project(db, admin=True)  # admin sees the top plan (1000)
    before = crawl_cap(db, u, p)
    projsettings.set_value(db, p.id, "max_pages", "3000")
    assert crawl_cap(db, u, p) == 3000 > before


def test_override_is_clamped(db):
    u, p = _project(db)
    projsettings.set_value(db, p.id, "max_pages", "999999999")
    assert crawl_cap(db, u, p) == HARD_MAX_PAGES
    projsettings.set_value(db, p.id, "time_budget_s", "1")
    assert time_budget(db, p) == 5


def test_time_budget_override_and_clear(db):
    u, p = _project(db)
    projsettings.set_value(db, p.id, "time_budget_s", "5")
    assert time_budget(db, p) == 5
    projsettings.set_value(db, p.id, "time_budget_s", "")  # back to the ENV default
    assert time_budget(db, p) == get_settings().crawl_time_budget_s


def test_truncated_run_is_recorded_as_time_budget(db):
    """The bug Fathi measured: a budget cut stored as done/NULL. The marker
    must survive finalisation so the UI can say 'incomplete' and offer resume."""
    import datetime as dt
    from app.core.crawler.crawl import _finalize_run
    from app.db.models import CrawlRun
    u, p = _project(db)
    run = CrawlRun(project_id=p.id, status="running")
    db.add(run); db.commit()
    _finalize_run(db, run, "running", "__time_budget__")
    row = db.query(CrawlRun).filter_by(id=run.id).one()
    assert row.error == "__time_budget__"

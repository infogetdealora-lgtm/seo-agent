"""One reader for the project's Search Console connection (Ahmed, 10 Dec).

The tracking page compared the connection status with 'connected', a value
nothing in the app writes, so a connected project showed "not connected" while
the connections page showed it connected. These tests keep the two pages on the
same row and the same status literal.
"""
import datetime as dt
import pathlib

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.core.gsc.conn import CATCHUP_AFTER_HOURS, newest_gsc, stale_project_ids
from app.db.models import Connection
from app.db.session import Base


@pytest.fixture()
def db(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'gsc.db'}")
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    yield session
    session.close()


def test_newest_gsc_takes_the_highest_id(db):
    db.add(Connection(project_id=1, type="gsc", status="disabled"))
    db.commit()
    newest = Connection(project_id=1, type="gsc", status="active")
    db.add(newest)
    db.commit()
    assert newest_gsc(db, 1).id == newest.id


def test_newest_gsc_is_none_without_a_row(db):
    assert newest_gsc(db, 99) is None


def test_tracking_page_compares_with_the_status_the_app_writes():
    html = (pathlib.Path(__file__).resolve().parents[1]
            / "app" / "web" / "templates" / "tracking.html").read_text(encoding="utf-8")
    assert "gsc.status == 'active'" in html
    assert "gsc.status == 'connected'" not in html


def test_stale_project_ids_only_takes_active_and_old(db):
    now = dt.datetime(2026, 12, 10, 6, 0, 0)
    db.add_all([
        Connection(project_id=1, type="gsc", status="active",
                   sync_attempted_at=now - dt.timedelta(hours=30)),
        Connection(project_id=2, type="gsc", status="active",
                   sync_attempted_at=now - dt.timedelta(hours=1)),
        Connection(project_id=3, type="gsc", status="active", sync_attempted_at=None),
        Connection(project_id=4, type="gsc", status="disabled", sync_attempted_at=None),
    ])
    db.commit()
    assert sorted(stale_project_ids(db, now=now)) == [1, 3]


def test_catchup_window_heals_before_the_card_calls_it_late():
    # 22h: a missed 06:00 is caught before the card's 26h «متأخرة» warning, and
    # a healthy daily sync is not repeated (2026-12-13).
    assert CATCHUP_AFTER_HOURS == 22

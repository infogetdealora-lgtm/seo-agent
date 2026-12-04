"""Phase 2: opportunity finders, weekly planner, health score."""
import datetime as dt
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from app.db.session import Base
from app.db.models import Project, GscQuery, Opportunity, Task
from app.core.opportunities import finders
from app.core.planner.weekly import generate_weekly_tasks, MAX_TASKS
from app.core.planner.dashboard import health_score, daily_series

TODAY = dt.date(2026, 12, 1)


@pytest.fixture()
def db():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    s = sessionmaker(bind=engine, expire_on_commit=False)()
    s.add(Project(id=1, name="Test", base_url="https://example.com"))
    s.commit()
    yield s
    s.close()


def add_row(db, query, page, clicks, impressions, position, days_ago):
    d = TODAY - dt.timedelta(days=days_ago)
    db.add(GscQuery(project_id=1, date=dt.datetime(d.year, d.month, d.day),
                    query=query, page=page, clicks=clicks,
                    impressions=impressions, ctr=clicks / max(impressions, 1),
                    position=position))
    db.commit()


def test_near_page_one(db):
    for d in range(10):
        add_row(db, "كود خصم نون", "https://example.com/noon", 2, 40, 13.0, d)
        add_row(db, "far query", "https://example.com/far", 1, 40, 45.0, d)
    out = finders.find_near_page_one(db, 1, TODAY)
    assert [o["target"] for o in out] == ["كود خصم نون"]
    assert out[0]["evidence"]["avg_position"] == pytest.approx(13.0)
    assert out[0]["evidence"]["impressions"] == 400


def test_min_impressions_floor(db):
    add_row(db, "rare", "https://example.com/r", 0, 5, 12.0, 1)
    assert finders.find_near_page_one(db, 1, TODAY) == []


def test_low_ctr(db):
    for d in range(10):
        add_row(db, "brand", "https://example.com/brand", 1, 200, 2.0, d)
    out = finders.find_low_ctr(db, 1, TODAY)
    assert len(out) == 1
    assert out[0]["evidence"]["expected_ctr"] == finders.EXPECTED_CTR[2]
    assert out[0]["evidence"]["missed_clicks_estimate"] > 0


def test_cannibalization(db):
    for d in range(5):
        add_row(db, "promo code", "https://example.com/a", 3, 60, 8.0, d)
        add_row(db, "promo code", "https://example.com/b", 2, 50, 11.0, d)
    out = finders.find_cannibalization(db, 1, TODAY)
    assert len(out) == 1
    assert len(out[0]["evidence"]["pages"]) == 2


def test_dropped(db):
    for d in range(35, 45):      # previous window: strong
        add_row(db, "old query", "https://example.com/old", 5, 100, 6.0, d)
    for d in range(0, 10):       # current window: collapsed
        add_row(db, "old query", "https://example.com/old", 0, 10, 25.0, d)
    out = finders.find_dropped(db, 1, TODAY)
    assert len(out) == 1
    assert out[0]["evidence"]["current_impressions"] < out[0]["evidence"]["previous_impressions"] * 0.3


def test_collect_replaces_open(db):
    for d in range(10):
        add_row(db, "x", "https://example.com/x", 1, 50, 12.0, d)
    first = finders.collect(db, 1, TODAY)
    second = finders.collect(db, 1, TODAY)
    assert len(first) == len(second) == 1
    assert db.query(Opportunity).filter_by(project_id=1, status="open").count() == 1


def test_weekly_tasks_have_evidence_and_caps(db):
    for i in range(15):
        for d in range(10):
            add_row(db, f"query{i}", f"https://example.com/p{i}", 1, 50, 12.0, d)
    finders.collect(db, 1, TODAY)
    tasks = generate_weekly_tasks(db, 1, TODAY)
    assert 1 <= len(tasks) <= MAX_TASKS
    for t in tasks:
        meta = t.linked_changes
        assert meta["evidence"] and meta["opportunity_id"]
        assert t.title_ar and t.title_en
        assert "rank" not in meta["effect_ar"]  # qualitative, no ranking promises
    # idempotent: regenerating the same week replaces, not duplicates
    again = generate_weekly_tasks(db, 1, TODAY)
    assert db.query(Task).filter_by(project_id=1, week=tasks[0].week, status="open").count() == len(again)


def test_health_score(db):
    for d in range(28):
        add_row(db, "top", "https://example.com/top", 20, 100, 2.0, d)
        add_row(db, "mid", "https://example.com/mid", 1, 60, 14.0, d)
    h = health_score(db, 1, TODAY)
    assert h and 0 <= h["total"] <= 100
    assert h["visibility"] == 50  # one of two meaningful queries in top 10
    assert h["clicks_7d"] > 0
    series = daily_series(db, 1, today=TODAY)
    assert len(series) == 28
    assert all("date" in d and "clicks" in d for d in series)


def test_health_score_empty(db):
    assert health_score(db, 1, TODAY) is None


def test_cannibalization_names_the_winner_page():
    import datetime as dt
    from app.db.session import SessionLocal, Base, engine
    from app.db.models import GscQuery, Project, User
    from app.core.opportunities.finders import find_cannibalization
    Base.metadata.create_all(engine)
    db = SessionLocal()
    u = User(email="b1@example.com", password_hash="x")
    db.add(u); db.commit()
    p = Project(user_id=u.id, name="B1", base_url="https://b1.example")
    db.add(p); db.commit()
    now = dt.datetime.combine(dt.date.today() - dt.timedelta(days=3), dt.time.min)
    db.add_all([
        GscQuery(project_id=p.id, date=now, query="كوبون نون", page="https://b1.example/a",
                 clicks=2, impressions=100, position=8),
        GscQuery(project_id=p.id, date=now, query="كوبون نون", page="https://b1.example/b",
                 clicks=9, impressions=60, position=6)])
    db.commit()
    out = find_cannibalization(db, p.id)
    db.close()
    assert out and out[0]["evidence"]["winner"] == "https://b1.example/b"
    assert out[0]["evidence"]["pages_count"] == 2

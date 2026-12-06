import datetime as dt
import os

os.environ.setdefault("DATABASE_URL", "sqlite:////tmp/rank_test.db")
os.environ.setdefault("SECRET_KEY", "test-secret-key")
from fastapi.testclient import TestClient  # noqa: E402
from app.main import app  # noqa: E402
from app.core.rank_tracker import daily_ranks  # noqa: E402
from app.db.models import GscQuery, Project  # noqa: E402
from app.db.session import SessionLocal  # noqa: E402


def test_daily_ranks_weighted_and_delta():
    TestClient(app).get("/health")  # startup creates the tables
    db = SessionLocal()
    from app.web import auth
    u = db.query(auth.User).filter_by(email="rk@zuhoor.dev").first() or auth.create_user(db, "rk@zuhoor.dev", "Passw0rd-rk", confirmed=True)
    p = Project(user_id=u.id, name="rk", base_url="https://rk.test")
    db.add(p); db.commit(); db.refresh(p)
    today = dt.date(2026, 12, 6)
    d1, d2 = dt.datetime(2026, 12, 1), dt.datetime(2026, 12, 4)
    for d, page, imp, pos in [(d1, "a", 90, 10.0), (d1, "b", 10, 20.0), (d2, "a", 50, 6.0)]:
        db.add(GscQuery(project_id=p.id, date=d, query="kw", page=page, impressions=imp, clicks=1, position=pos))
    db.commit()
    r = daily_ranks(db, p.id, today=today)
    assert len(r) == 1 and r[0]["query"] == "kw"
    assert r[0]["first"] == 11.0 and r[0]["last"] == 6.0 and r[0]["delta"] == -5.0
    assert r[0]["impressions"] == 150 and len(r[0]["series"]) == 2
    assert daily_ranks(db, p.id + 999, today=today) == []
    db.close()

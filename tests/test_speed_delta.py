"""The "vs previous" column on the speed page.

Two rules, both from what the page shows (parent, 2026-12-11):
  - the difference of a metric is printed in the unit of the value column and
    rounded like it, never as the raw stored number;
  - a run is only compared with the previous run of the same URL and the same
    device.
"""
import os
os.environ.setdefault("DATABASE_URL", "sqlite:////tmp/speed_delta_test.db")
os.environ.setdefault("SECRET_KEY", "test-secret-key")

from app.db.session import Base, engine, SessionLocal
from app.db.models import PageSpeedResult, Project, User
from app.web.routes_speed import _delta, _metric_delta, _history

MOBILE = {"lcp": {"display": "2.3 s", "value": 2300.0},
          "cls": {"display": "0.116", "value": 0.116348},
          "tbt": {"display": "200 ms", "value": 200.0},
          "si": {"display": "3.0 s", "value": 3000.0}}
PREVIOUS = {"lcp": {"display": "1.9 s", "value": 1918.5},
            "cls": {"display": "0.000", "value": 0.0},
            "tbt": {"display": "490 ms", "value": 487.5},
            "si": {"display": "3.1 s", "value": 3100.0}}


def test_metric_delta_uses_the_unit_on_screen():
    assert _metric_delta(MOBILE, PREVIOUS, "lcp") == "+0.4 s"
    assert _metric_delta(MOBILE, PREVIOUS, "tbt") == "-288 ms"
    assert _metric_delta(MOBILE, PREVIOUS, "si") == "-0.1 s"


def test_cls_delta_is_rounded_not_a_long_float():
    # the old code printed "+0.1163481794752997" next to a value of "0.116"
    assert _metric_delta(MOBILE, PREVIOUS, "cls") == "+0.116"


def test_no_change_reads_as_zero_in_the_same_unit():
    same = {"lcp": {"display": "2.3 s", "value": 2300.0}}
    assert _metric_delta(same, {"lcp": {"display": "2.3 s", "value": 2304.0}}, "lcp") == "0.0 s"


def test_missing_side_is_blank_not_zero():
    assert _metric_delta(MOBILE, {}, "lcp") == ""
    assert _metric_delta({}, PREVIOUS, "lcp") == ""


def test_score_delta_is_whole_points():
    assert _delta({"performance": 88}, {"performance": 83}, "performance") == "+5"
    assert _delta({"performance": 80}, {"performance": 80}, "performance") == "0"
    assert _delta({"performance": 80}, {"performance": 91}, "performance") == "-11"


def _project(db):
    import uuid
    u = User(email=f"speed-delta-{uuid.uuid4().hex[:8]}@test.local",
             password_hash="!", plan="free")
    db.add(u)
    db.commit()
    p = Project(name="P", base_url="https://example.com", user_id=u.id)
    db.add(p)
    db.commit()
    return p


def _row(db, pid, url, strategy, performance, status="done"):
    row = PageSpeedResult(project_id=pid, url=url, strategy=strategy,
                          status=status,
                          scores={"performance": performance, "accessibility": 97,
                                  "best_practices": 100, "seo": 100},
                          metrics=MOBILE, audits=[])
    db.add(row)
    db.commit()
    return row


def test_comparison_is_the_same_url_and_device_only():
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    db = SessionLocal()
    try:
        p = _project(db)
        _row(db, p.id, "https://example.com/a", "mobile", 70)
        newest = _row(db, p.id, "https://example.com/a", "mobile", 88)
        _row(db, p.id, "https://example.com/a", "desktop", 99)   # other device
        _row(db, p.id, "https://example.com/b", "mobile", 60)    # other URL
        runs = _history(db, p.id, "https://example.com/a", "mobile")
        assert [r.id for r in runs] == [newest.id, newest.id - 1]
        assert runs[0].scores["performance"] == 88
        assert runs[1].scores["performance"] == 70   # not the desktop or other-URL run
    finally:
        db.close()

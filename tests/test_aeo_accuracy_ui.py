"""The AEO screen's accuracy block: ratios from stored claims, never a fake 100%."""
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.db.models import AeoClaim, Base, Project
from app.web.routes_aeo import accuracy_for_ui


@pytest.fixture()
def db():
    eng = create_engine("sqlite://")
    Base.metadata.create_all(eng)
    s = sessionmaker(bind=eng)()
    s.add(Project(id=7, user_id=1, name="كوبوناتكم", base_url="https://couponatkom.com"))
    s.commit()
    yield s
    s.close()


def test_no_claims_reads_as_not_measured(db):
    assert accuracy_for_ui(db, 7) == {"available": False}


def test_matched_and_unmatched_claims_give_a_ratio_and_a_target(db):
    db.add_all([
        AeoClaim(project_id=7, run_id="r1", answer_id=1, claim="1,200 ريال", matched=True),
        AeoClaim(project_id=7, run_id="r1", answer_id=2, claim="9999 ريال", matched=False),
        AeoClaim(project_id=7, run_id="r1", answer_id=2, claim="free", matched=True),
    ])
    db.commit()
    got = accuracy_for_ui(db, 7)
    assert got["available"] is True
    assert got["claims"] == 3 and got["matched"] == 2
    assert got["accuracy"] == 0.667
    assert got["unmatched"] == [{"claim": "9999 ريال", "answer_id": 2}]


def test_another_projects_claims_never_leak_in(db):
    db.add(Project(id=8, user_id=1, name="other", base_url="https://other.test"))
    db.add(AeoClaim(project_id=8, run_id="r9", answer_id=9, claim="free", matched=False))
    db.commit()
    assert accuracy_for_ui(db, 7) == {"available": False}

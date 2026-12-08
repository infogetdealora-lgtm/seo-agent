"""CSV import for the change engine.

The rule these tests protect: a pasted spreadsheet can only ever create
proposals. Nothing imported is approved or applied by the import itself.
"""
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.core.changes import engine
from app.db.models import Base, Change, Project


@pytest.fixture()
def db():
    eng = create_engine("sqlite://")
    Base.metadata.create_all(eng)
    s = sessionmaker(bind=eng)()
    s.add(Project(id=1, user_id=1, name="p", base_url="https://example.com"))
    s.commit()
    yield s
    s.close()


HEADER = "entity_type,entity_id,field,before,after,reason_ar\n"


def test_import_creates_proposed_changes(db):
    text = HEADER + "post,12,title,Old title,New title,أقصر وأنسب للبحث\n"
    got = engine.import_csv(db, 1, text)
    assert got["created"] == 1 and got["invalid"] == 0
    row = db.query(Change).one()
    assert row.status == "proposed"
    assert (row.entity_type, row.entity_id, row.field) == ("post", "12", "title")
    assert row.after == "New title"
    assert row.applied_at is None


def test_reimport_of_the_same_field_updates_instead_of_duplicating(db):
    engine.import_csv(db, 1, HEADER + "post,12,title,Old,A\n")
    got = engine.import_csv(db, 1, HEADER + "post,12,title,Old,B\n")
    assert got["updated"] == 1 and got["created"] == 0
    assert db.query(Change).count() == 1
    assert db.query(Change).one().after == "B"


def test_a_row_that_changes_nothing_is_counted_not_written(db):
    got = engine.import_csv(db, 1, HEADER + "post,12,title,Same,Same\n")
    assert got["unchanged"] == 1
    assert db.query(Change).count() == 0


def test_missing_columns_is_refused_before_any_write(db):
    got = engine.import_csv(db, 1, "entity_id,field\n12,title\n")
    assert got["invalid"] == 1
    assert got["errors"][0]["code"] == "missing_columns"
    assert db.query(Change).count() == 0


def test_empty_file_is_refused(db):
    got = engine.import_csv(db, 1, "   \n")
    assert got["errors"][0]["code"] == "empty_file"
    assert db.query(Change).count() == 0


def test_a_row_missing_a_value_is_reported_with_its_line(db):
    text = HEADER + "post,12,title,Old,New\npost,,title,Old,New\n"
    got = engine.import_csv(db, 1, text)
    assert got["created"] == 1
    assert got["invalid"] == 1
    assert got["errors"][0]["line"] == 3
    assert got["errors"][0]["columns"] == ["entity_id"]


def test_the_row_cap_stops_reading_and_says_so(db):
    rows = "".join(f"post,{i},title,Old{i},New{i}\n" for i in range(1, 8))
    got = engine.import_csv(db, 1, HEADER + rows, limit=5)
    assert got["rows"] == 6
    assert got["created"] == 5
    assert got["errors"][-1]["code"] == "too_many_rows"
    assert db.query(Change).count() == 5


def test_a_bom_and_upper_case_headers_still_work(db):
    text = "\ufeffENTITY_TYPE,entity_id,Field,after\npost,12,title,New\n"
    got = engine.import_csv(db, 1, text)
    assert got["created"] == 1
    assert db.query(Change).one().field == "title"

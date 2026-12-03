"""Kareem's Phase 3 review fixes: CSV formula injection, junk alt names,
advanced fields locked by default."""
import io
import csv as _csv

from app.core.csvsafe import safe_cell, safe_row
from app.core.changes import altfix
from app.core.changes.fields import is_advanced
from app.core.connectors.wordpress import WordPressConnector, WordPressError


def test_csv_cells_that_look_like_formulas_are_prefixed():
    for bad in ("=1+1", "+SUM(A1)", "-2+3", "@cmd", "\tx", "\rx"):
        assert safe_cell(bad).startswith("'"), bad
    # ordinary text is untouched, and None becomes an empty cell
    assert safe_cell("تأشيرة تركيا") == "تأشيرة تركيا"
    assert safe_cell(None) == ""
    assert safe_row(["=a", "b", None]) == ["'=a", "b", ""]


def test_changes_csv_export_never_starts_a_cell_with_a_formula(tmp_path):
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from app.db.session import Base
    from app.db.models import Change, Project
    from app.core.changes import engine

    eng = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(eng)
    db = sessionmaker(bind=eng)()
    db.add(Project(id=1, name="p", base_url="https://p.test"))
    db.add(Change(project_id=1, entity_type="post", entity_id="1", field="title",
                  before="=cmd|'/C calc'!A0", after="+HYPERLINK(1)",
                  reason_ar="@SUM(1)", status="proposed"))
    db.commit()
    body = engine.export_csv(db, 1)
    rows = list(_csv.reader(io.StringIO(body)))
    assert rows[0][0] == "id"
    data = rows[1]
    assert data[4].startswith("'=") and data[5].startswith("'+")
    assert data[10].startswith("'@")
    db.close()


def test_alt_suggestion_ignores_random_file_names_and_extension_words():
    assert altfix.suggest("https://x.test/wp/9f8e7d6c5b4a.png", "دليل العمرة") == ""
    assert altfix.suggest("https://x.test/wp/png.png", "دليل") == ""
    assert altfix.suggest("https://x.test/wp/IMG_20240102_123456.jpg", "دليل") == ""
    # a name that says something still wins, cleaned of the noise
    assert altfix.suggest("https://x.test/wp/visa-turkey-1024x768.png", "دليل") \
        .startswith("visa turkey")


def test_image_entity_key_stays_within_the_column():
    long_url = "https://cdn.example.test/" + "a" * 60 + "/" + "very-long-image-file-name.png"
    key = altfix.image_key(long_url)
    assert len(key) <= altfix.MAX_ENTITY_ID
    assert key.startswith("name:")
    short = "https://x.test/a.png"
    assert altfix.image_key(short) == short


def test_advanced_fields_are_locked_by_default():
    assert is_advanced("slug") and is_advanced("content")
    assert not is_advanced("title")
    wp = WordPressConnector("https://wp.test", "u", "p")
    assert wp.allow_advanced is False
    caps = wp.capabilities()
    assert caps["advanced_fields"] == ["slug", "content"]
    assert caps["advanced_enabled"] is False
    try:
        wp.update_entity(12, {"slug": "new"})
    except WordPressError as exc:
        assert "advanced field locked" in str(exc)
    else:
        raise AssertionError("slug write should be refused while locked")


def test_advanced_fields_toggle_unlocks_and_relocks():
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from app.db.session import Base
    from app.db.models import Project
    from app.core.changes.fields import FLAG_KEY
    from app.core.projsettings import get_flag, set_flag

    eng = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(eng)
    db = sessionmaker(bind=eng)()
    db.add(Project(id=1, name="p", base_url="https://p.test"))
    db.commit()
    assert get_flag(db, 1, FLAG_KEY) is False
    set_flag(db, 1, FLAG_KEY, True)
    assert get_flag(db, 1, FLAG_KEY) is True
    set_flag(db, 1, FLAG_KEY, False)
    assert get_flag(db, 1, FLAG_KEY) is False
    db.close()


def test_deleting_a_project_removes_its_settings_rows():
    """A new project table must be cleaned up too, or project deletion hits an
    FK violation on the live database (seen in the Render log, 2026-12-04)."""
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from app.db.session import Base
    from app.db.models import Project, ProjectSetting
    from app.core.changes.fields import FLAG_KEY
    from app.core.projsettings import set_flag
    from app.web.routes import _delete_project_data

    eng = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(eng)
    db = sessionmaker(bind=eng)()
    db.add(Project(id=1, name="p", base_url="https://p.test"))
    db.commit()
    set_flag(db, 1, FLAG_KEY, True)
    assert db.query(ProjectSetting).filter_by(project_id=1).count() == 1
    _delete_project_data(db, 1)
    db.query(Project).filter_by(id=1).delete()
    db.commit()
    assert db.query(ProjectSetting).filter_by(project_id=1).count() == 0
    db.close()


def test_project_delete_covers_every_table_with_an_fk_on_projects():
    """Karim's automated check, in the suite: no table with a foreign key on
    projects may be missing from _delete_project_data."""
    from sqlalchemy import create_engine, inspect
    from app.db.session import Base
    import app.db.models  # noqa: F401  (register every table)
    from app.web.routes import _delete_project_data

    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    insp = inspect(engine)
    fk_tables = set()
    for table in insp.get_table_names():
        for fk in insp.get_foreign_keys(table):
            if fk.get("referred_table") == "projects":
                fk_tables.add(table)
    assert "project_settings" in fk_tables

    # _delete_project_data must touch every one of them: prove it by deleting a
    # project with PRAGMA foreign_keys=ON, so an uncovered table raises.
    from sqlalchemy import event
    from sqlalchemy.orm import sessionmaker
    from app.db.models import Project
    from app.core.changes.fields import FLAG_KEY
    from app.core.projsettings import set_flag

    @event.listens_for(engine, "connect")
    def _fk_on(dbapi_conn, _rec):
        dbapi_conn.execute("PRAGMA foreign_keys=ON")

    Session = sessionmaker(bind=engine)
    db = Session()
    db.add(Project(id=7, name="p", base_url="https://p.test"))
    db.commit()
    set_flag(db, 7, FLAG_KEY, True)
    _delete_project_data(db, 7)
    db.query(Project).filter_by(id=7).delete()
    db.commit()      # a table left behind raises IntegrityError here
    db.close()

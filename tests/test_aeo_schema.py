"""The AEO layer's four tables: model, migration and rollback agree."""
import pathlib

from sqlalchemy import create_engine, inspect

from app.db.models import Base, AeoAnswer, AeoClaim, AeoQuestion, AeoScore

ROOT = pathlib.Path(__file__).resolve().parents[1]
TABLES = ("aeo_questions", "aeo_answers", "aeo_scores", "aeo_claims")


def test_the_four_tables_exist_on_the_metadata():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    names = set(inspect(engine).get_table_names())
    for name in TABLES:
        assert name in names, name


def test_every_table_carries_its_project_so_a_tenant_cannot_mix():
    for model in (AeoQuestion, AeoAnswer, AeoScore, AeoClaim):
        cols = {c.name for c in model.__table__.columns}
        assert "project_id" in cols, model.__name__


def test_a_score_keeps_the_sentence_it_came_from():
    cols = {c.name for c in AeoScore.__table__.columns}
    assert {"mentioned", "cited", "recommended", "position", "evidence"} <= cols


def test_a_claim_keeps_the_page_it_came_from():
    cols = {c.name for c in AeoClaim.__table__.columns}
    assert "source_url" in cols and "claim" in cols


def test_the_migration_revises_the_keyword_volume_revision():
    src = (ROOT / "migrations/versions/0006_aeo.py").read_text(encoding="utf-8")
    assert 'revision = "0006_aeo"' in src
    assert 'down_revision = "0005_keyword_volume"' in src
    for name in TABLES:
        assert f'"{name}"' in src, name


def test_the_rollback_drops_every_table_it_created():
    src = (ROOT / "migrations/versions/0006_aeo.py").read_text(encoding="utf-8")
    tail = src.split("def downgrade()")[1]
    # the downgrade walks the same constant the upgrade built from
    assert "for name in TABLES" in tail and "drop_table(name)" in tail
    const = src.split("TABLES = (")[1].split(")")[0]
    for name in TABLES:
        assert f'"{name}"' in const, name

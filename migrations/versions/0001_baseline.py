"""baseline: the schema as the app created it before alembic existed

Revision ID: 0001_baseline
Revises:
Create Date: 2026-12-06

The app builds its tables from SQLAlchemy metadata at startup (Base.metadata.
create_all in app/main.py), so the schema already exists in every environment.
This revision records that starting point. Its upgrade() runs the same
create_all, so an empty database can be built by the migrations alone and the
next change has real tables to alter; on a database that already has them it
does nothing.

Rollback: downgrade() is empty on purpose - dropping the baseline would drop the
whole schema, and a rollback that destroys the database is not a rollback. The
way back from a baseline is a restore, which is why the first real migration is
the one that must carry a working downgrade.
"""
from alembic import op

revision = "0001_baseline"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    from app.db.models import Base
    Base.metadata.create_all(bind=op.get_bind())


def downgrade() -> None:
    pass

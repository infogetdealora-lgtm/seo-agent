"""Every schema change carries a written rollback (item 84).

alembic was in requirements.txt with no alembic.ini, no migrations directory and
no rollback anywhere, so "every DB change comes with a migration and a written
rollback" was a rule nobody could follow. Proved here: the environment loads,
there is exactly one head, and every revision has a real downgrade() - a
migration that cannot be undone is not finished.
"""
import pathlib
import re

from alembic.config import Config
from alembic.script import ScriptDirectory

ROOT = pathlib.Path(__file__).resolve().parent.parent


def _script():
    return ScriptDirectory.from_config(Config(str(ROOT / "alembic.ini")))


def test_the_environment_loads_and_has_one_head():
    heads = _script().get_heads()
    assert len(heads) == 1, heads


def test_the_baseline_is_the_root():
    rev = _script().get_revision("0001_baseline")
    assert rev is not None and rev.down_revision is None


def test_every_revision_has_a_downgrade_function():
    for rev in _script().walk_revisions():
        src = pathlib.Path(rev.path).read_text()
        assert re.search(r"^def downgrade\(\) -> None:", src, re.M), rev.revision
        assert "def upgrade() -> None:" in src, rev.revision


def test_the_rollback_is_not_only_a_comment():
    """A downgrade that is `pass` on a real change is a missing rollback.

    The baseline is the one exception, and it says why: dropping the baseline
    would drop the schema.
    """
    for rev in _script().walk_revisions():
        if rev.revision == "0001_baseline":
            continue
        src = pathlib.Path(rev.path).read_text()
        body = src.split("def downgrade() -> None:", 1)[1]
        assert body.strip() and body.strip().splitlines()[0].strip() != "pass", rev.revision


def test_the_config_points_at_the_app_database():
    ini = (ROOT / "alembic.ini").read_text()
    assert "script_location = migrations" in ini
    env = (ROOT / "migrations" / "env.py").read_text()
    assert "get_settings().database_url" in env
    assert "target_metadata = Base.metadata" in env

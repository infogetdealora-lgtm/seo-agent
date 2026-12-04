"""Every table with an FK to projects.id must be cleaned by _delete_project_data.

_delete_project_data now walks Base.metadata.sorted_tables in reverse, so new
tables are covered by construction. This test pins that: every table with an FK
on projects must have a project_id column (what the walk keys on), and the
function must use the schema walk. The row-level proof (a row in every table,
foreign keys enforced) is in test_review_fixes.py."""
import inspect

from app.db.session import Base
from app.db import models  # noqa
from app.web import routes


def test_every_project_fk_table_is_deleted():
    src = inspect.getsource(routes._delete_project_data)
    assert "reversed(Base.metadata.sorted_tables)" in src
    missing = []
    for t in Base.metadata.sorted_tables:
        for fk in t.foreign_keys:
            if fk.column.table.name == "projects" and t.name != "projects":
                if fk.parent.name != "project_id":
                    missing.append(t.name)
    assert not missing, f"FK to projects not on a project_id column: {missing}"

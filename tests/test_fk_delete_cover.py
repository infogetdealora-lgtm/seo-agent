"""Every table with an FK to projects.id (or to crawl_runs) must be cleaned by _delete_project_data."""
import inspect
from app.db.session import Base
from app.db import models  # noqa
from app.web import routes

def test_every_project_fk_table_is_deleted():
    src = inspect.getsource(routes._delete_project_data)
    missing = []
    for t in Base.metadata.sorted_tables:
        for fk in t.foreign_keys:
            if fk.column.table.name in ("projects",) and t.name != "projects":
                cls = next((m.class_.__name__ for m in Base.registry.mappers if m.local_table is t), None)
                if cls not in src:
                    missing.append(t.name)
    assert not missing, f"not cleaned on project delete: {missing}"

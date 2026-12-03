"""Per-project switches that must survive a deploy.

Stored in their own table so a new switch never needs an ALTER on a live
database (the app creates tables with create_all).
"""
from __future__ import annotations

from app.db.models import ProjectSetting


def get_flag(db, project_id: int, key: str, default: bool = False) -> bool:
    row = (db.query(ProjectSetting)
           .filter_by(project_id=project_id, key=key).first())
    return default if row is None else (row.value or "") == "1"


def get_value(db, project_id: int, key: str, default: str = "") -> str:
    row = (db.query(ProjectSetting)
           .filter_by(project_id=project_id, key=key).first())
    return default if row is None else (row.value or "")


def set_value(db, project_id: int, key: str, value: str) -> None:
    row = (db.query(ProjectSetting)
           .filter_by(project_id=project_id, key=key).first())
    if row is None:
        db.add(ProjectSetting(project_id=project_id, key=key, value=value))
    else:
        row.value = value
    db.commit()


def set_flag(db, project_id: int, key: str, on: bool) -> None:
    row = (db.query(ProjectSetting)
           .filter_by(project_id=project_id, key=key).first())
    value = "1" if on else "0"
    if row is None:
        db.add(ProjectSetting(project_id=project_id, key=key, value=value))
    else:
        row.value = value
    db.commit()

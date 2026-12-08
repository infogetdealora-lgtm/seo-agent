"""Change engine (Phase 3 of the plan): every write to a client site is a Change row.

Lifecycle: proposed -> approved -> applied -> verified, or rolled_back / rejected.
Hard rule: nothing reaches a client site unless its status is exactly "approved".
Every step is recorded on the row (who approved, when applied, when verified),
so a silent failure is never silent.
"""
from __future__ import annotations

import datetime as dt

from sqlalchemy.orm import Session

from app.db.models import Change

STATUSES = ("proposed", "approved", "applied", "verified", "rolled_back", "rejected")


class ChangeError(Exception):
    """A lifecycle step was attempted out of order, or the site refused the write."""


def _clean(v) -> str:
    return "" if v is None else str(v).strip()


def propose(db: Session, project_id: int, entity_type: str, entity_id, field: str,
            before, after, reason_ar: str = "") -> Change | None:
    """Record a proposed change. Returns None when there is nothing to change."""
    before, after = _clean(before), _clean(after)
    if before == after:
        return None
    row = (db.query(Change)
           .filter_by(project_id=project_id, entity_type=entity_type,
                      entity_id=str(entity_id), field=field, status="proposed")
           .first())
    if row:  # keep one pending proposal per field, refreshed with the newest values
        row.before, row.after = before, after
        if reason_ar:
            row.reason_ar = reason_ar
    else:
        row = Change(project_id=project_id, entity_type=entity_type,
                     entity_id=str(entity_id), field=field, before=before,
                     after=after, reason_ar=reason_ar, status="proposed")
        db.add(row)
    db.commit()
    db.refresh(row)
    return row


def preview(change: Change) -> dict:
    """What the user sees before approving: field, current value, new value."""
    return {"id": change.id, "entity_type": change.entity_type,
            "entity_id": change.entity_id, "field": change.field,
            "before": change.before or "", "after": change.after or "",
            "reason_ar": change.reason_ar or "", "status": change.status,
            "changes_something": _clean(change.before) != _clean(change.after)}


def approve(db: Session, change: Change, who: str) -> Change:
    if change.status != "proposed":
        raise ChangeError(f"cannot approve a change with status {change.status}")
    if _clean(change.before) == _clean(change.after):
        raise ChangeError("nothing to change")
    change.status = "approved"
    change.approved_by = who
    db.commit()
    return change


def reject(db: Session, change: Change) -> Change:
    if change.status not in ("proposed", "approved"):
        raise ChangeError(f"cannot reject a change with status {change.status}")
    change.status = "rejected"
    db.commit()
    return change


def apply(db: Session, change: Change, connector) -> Change:
    """Write the approved value through the platform connector."""
    if change.status != "approved":
        raise ChangeError("only an approved change can be applied")
    try:
        connector.update_entity(change.entity_id, {change.field: change.after or ""})
    except Exception as exc:  # the site refused: keep the row approved, report why
        raise ChangeError(f"platform refused the write: {exc}") from exc
    change.status = "applied"
    change.applied_at = dt.datetime.utcnow()
    db.commit()
    return change


def verify(db: Session, change: Change, connector) -> bool:
    """Re-read the entity from the site and compare with what we asked for."""
    if change.status not in ("applied", "verified"):
        raise ChangeError("only an applied change can be verified")
    entity = connector.get_entity(change.entity_id) or {}
    got = _clean(entity.get(change.field))
    ok = got == _clean(change.after)
    if ok and change.status != "verified":
        change.status = "verified"
        change.verified_at = dt.datetime.utcnow()
        db.commit()
    return ok


def rollback(db: Session, change: Change, connector) -> Change:
    """Put the previous value back on the site and confirm it landed.

    A rollback that only *looks* done is worse than a failed one: the owner
    would believe the site is back to its old state while it is not. So the
    write is checked against a fresh read, and a site that refuses (or ignores)
    the write leaves the change where it was and says why.
    """
    if change.status not in ("applied", "verified"):
        raise ChangeError("only an applied or verified change can be rolled back")
    if change.field == "content" and not _clean(change.before):
        raise ChangeError(
            "rollback refused: the previous content is empty, and writing it "
            "would blank the page")
    try:
        connector.update_entity(change.entity_id, {change.field: change.before or ""})
    except Exception as exc:  # the site refused: keep the row as it was, report why
        raise ChangeError(f"platform refused the rollback: {exc}") from exc
    try:
        entity = connector.get_entity(change.entity_id) or {}
    except Exception as exc:
        raise ChangeError(f"rolled back but could not re-read the page: {exc}") from exc
    if _clean(entity.get(change.field)) != _clean(change.before):
        raise ChangeError(
            "platform did not take the rollback: the page still shows a "
            "different value")
    change.status = "rolled_back"
    db.commit()
    return change


def export_csv(db: Session, project_id: int) -> str:
    """Every change of a project as CSV, for platforms with no write API."""
    import csv
    import io

    rows = (db.query(Change).filter_by(project_id=project_id)
            .order_by(Change.id.desc()).all())
    buf = io.StringIO()
    w = csv.writer(buf)
    from app.core.csvsafe import safe_row
    w.writerow(["id", "entity_type", "entity_id", "field", "before", "after",
                "status", "approved_by", "applied_at", "verified_at", "reason_ar"])
    for c in rows:
        w.writerow(safe_row([c.id, c.entity_type, c.entity_id, c.field, c.before,
                             c.after, c.status, c.approved_by or "",
                             c.applied_at.isoformat() if c.applied_at else "",
                             c.verified_at.isoformat() if c.verified_at else "",
                             c.reason_ar or ""]))
    return buf.getvalue()


IMPORT_COLUMNS = ("entity_type", "entity_id", "field", "after")
IMPORT_MAX_ROWS = 500


def import_csv(db: Session, project_id: int, text: str,
               limit: int = IMPORT_MAX_ROWS) -> dict:
    """Turn a CSV of proposed edits into proposed Change rows.

    The owner fills a spreadsheet instead of a form: one row per edit, with
    entity_type, entity_id, field and the new value. Nothing here approves or
    applies anything — every imported row lands as "proposed" and still goes
    through preview, approve, apply, verify, so a pasted file can never write
    to a client site on its own.
    """
    import csv
    import io

    summary = {"created": 0, "updated": 0, "unchanged": 0, "invalid": 0,
               "errors": [], "rows": 0}
    raw = (text or "").lstrip("\ufeff")
    if not raw.strip():
        summary["errors"].append({"line": 0, "code": "empty_file"})
        summary["invalid"] = 1
        return summary

    reader = csv.DictReader(io.StringIO(raw))
    header = [((name or "").strip().lower()) for name in (reader.fieldnames or [])]
    missing = [c for c in IMPORT_COLUMNS if c not in header]
    if missing:
        summary["errors"].append({"line": 1, "code": "missing_columns",
                                  "columns": missing})
        summary["invalid"] = 1
        return summary

    for index, row in enumerate(reader, start=2):
        summary["rows"] += 1
        if summary["rows"] > max(1, int(limit)):
            summary["errors"].append({"line": index, "code": "too_many_rows"})
            summary["invalid"] += 1
            break
        values = {(k or "").strip().lower(): _clean(v)
                  for k, v in row.items() if isinstance(k, str)}
        missing_field = [c for c in IMPORT_COLUMNS if not values.get(c)]
        if missing_field:
            summary["errors"].append({"line": index, "code": "missing_value",
                                      "columns": missing_field})
            summary["invalid"] += 1
            continue
        exists = (db.query(Change)
                  .filter_by(project_id=project_id,
                             entity_type=values["entity_type"],
                             entity_id=values["entity_id"],
                             field=values["field"], status="proposed")
                  .first() is not None)
        row_obj = propose(db, project_id, values["entity_type"], values["entity_id"],
                          values["field"], values.get("before", ""), values["after"],
                          values.get("reason_ar", ""))
        if row_obj is None:
            summary["unchanged"] += 1
        elif exists:
            summary["updated"] += 1
        else:
            summary["created"] += 1
    return summary

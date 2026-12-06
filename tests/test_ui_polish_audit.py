"""UI polish, 2026-12-06: the /settings/ai pills and the /admin/audit table.

Measured on a96f9ac9: `.pill` rendered 11.52px (below the 12px floor), and the
audit table was 1153px wide inside a 967px container at 1024 (+186 overflow)
because emails, IPs and raw JSON carry no spaces. Both are asserted here from
the real responses, not from a helper.
"""
import os

os.environ.setdefault("DATABASE_URL", "sqlite:////tmp/ui_polish_test.db")
os.environ.setdefault("SECRET_KEY", "test-secret-key")

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.main import app  # noqa: E402
from app.web import auth, csrf  # noqa: E402

LONG_DETAIL = {"field": "plan", "to": "growth", "note": "x" * 80}


def _client(user) -> TestClient:
    c = TestClient(app, follow_redirects=False)
    c.cookies.set("sa_session", auth._signer().dumps({"u": user.email}))
    c.cookies.set(csrf.COOKIE, csrf.token_for(user.email))
    return c


@pytest.fixture()
def admin():
    from app.db.models import AdminAudit, User
    from app.db.session import SessionLocal

    db = SessionLocal()
    user = db.query(User).filter_by(email="polish-admin@zuhoor.dev").first()
    if user is None:
        user = auth.create_user(db, "polish-admin@zuhoor.dev", "Passw0rd-x", confirmed=True)
        user.is_admin = True
        db.commit()
    db.query(AdminAudit).filter_by(actor_email=user.email).delete()
    db.add(AdminAudit(
        actor_email=user.email,
        action="user.update",
        target_email="a-very-long-target-address@somewhere.example",
        detail=LONG_DETAIL,
        ip="203.0.113.42",
    ))
    db.commit()
    db.close()
    yield user


def test_settings_ai_pill_is_at_least_12px(admin):
    """`.pill` was 0.72rem = 11.52px; the floor is 12px = 0.75rem."""
    html = _client(admin).get("/settings/ai").text
    assert ".pill{font-size:.75rem" in html
    assert "font-size:.72rem" not in html.split(".pill{", 1)[1][:40]


def test_audit_table_wraps_instead_of_overflowing(admin):
    """Fixed layout + explicit columns + anywhere-wrapping is what removes the
    +186px overflow at 1024 and the +95px at 1280."""
    html = _client(admin).get("/admin/audit").text
    assert "table-layout:fixed" in html
    assert "<colgroup>" in html
    assert html.count("<col style=") == 6
    # When is 145px of 967 (15%) so the bare timestamp stays on one line;
    # Actor and Account give up 24.6px each for it (19.7% -> 17.1%).
    assert '<col style="width:15%">' in html
    assert '<col style="width:17.1%">' in html
    assert '<col style="width:19.7%"><col style="width:13.5%">' in html
    assert ".table-wrap td.when{white-space:nowrap}" in html
    assert "overflow-wrap:anywhere" in html
    # the mobile card layout below 721px must stay untouched
    assert "@media (min-width:721px)" in html


def test_audit_detail_shows_short_label_with_full_json_in_title(admin):
    """A 147-character JSON blob in the Details column is unreadable; the cell
    shows a short label and the whole JSON lives in the title attribute."""
    html = _client(admin).get("/admin/audit").text
    assert "field: plan" in html, "the cell must show a readable label, not raw JSON"
    assert "to: growth" in html
    assert "…" in html, "the visible Details text must be truncated"
    assert "&#34;note&#34;" in html, "the full JSON must be kept in the title attribute"
    assert "x" * 80 in html

def test_audit_when_cell_is_bare_and_keeps_the_zone_in_title(admin):
    """The When cell showed '2026-12-06 10:53 (Cairo time)', which needs ~206px
    and wrapped onto 5 lines in a 96px column. The cell now shows the bare
    stamp and carries the zone in the title."""
    html = _client(admin).get("/admin/audit").text
    from app import i18n

    zone = i18n.t("time.tz", "ar")
    assert 'class="when"' in html
    assert f" ({zone})</td>" not in html, "the zone must leave the cell text"
    assert f'title="2026-12-06 10:53 ({zone})"' in html or f"({zone})\"" in html
    assert "(Cairo time)" not in html

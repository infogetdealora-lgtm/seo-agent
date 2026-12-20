"""The scan-report email is opt-in, and it never breaks a scan.

Ahmed (2026-12-09, item س-61): the channel is email to the account address he
already has. Off by default, one switch in /settings/account, and a mail server
that is down must never turn a finished scan into a failed one.
"""
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.core import notify
from app.db.models import Base, CrawlRun, Issue, Project, User, UserFlag
from app.db.session import get_db
from app.main import app
from app.web import auth


@pytest.fixture
def env():
    eng = create_engine("sqlite://", connect_args={"check_same_thread": False},
                        poolclass=StaticPool)
    Base.metadata.create_all(eng)
    S = sessionmaker(bind=eng, autoflush=False, expire_on_commit=False)
    s = S()
    a = User(email="a@x.test", password_hash=auth.hash_password("Passw0rd-a"),
             plan="free", is_active=True, email_confirmed=True)
    s.add(a)
    s.flush()
    p = Project(name="A", base_url="https://a.test", user_id=a.id)
    s.add(p)
    s.flush()
    run = CrawlRun(project_id=p.id, status="done")
    s.add(run)
    s.flush()
    s.add_all([Issue(crawl_run_id=run.id, check_id="broken_link", severity="high"),
               Issue(crawl_run_id=run.id, check_id="broken_link", severity="high"),
               Issue(crawl_run_id=run.id, check_id="no_title", severity="medium")])
    s.commit()

    def _db():
        d = S()
        try:
            yield d
        finally:
            d.close()

    app.dependency_overrides[get_db] = _db
    yield s, a, p, run
    app.dependency_overrides.clear()


def _c(u):
    c = TestClient(app, follow_redirects=False)
    c.cookies.set("sa_session", auth._signer().dumps({"u": u.email}))
    return c


def _flag(s, uid):
    s.expire_all()
    return s.query(UserFlag).filter_by(user_id=uid, key=notify.FLAG).first()


def test_switch_is_off_by_default(env):
    s, a, _p, _r = env
    body = _c(a).get("/settings/account").text
    assert "settings/account/notifications" in body
    assert 'name="notify_on" value="1" checked' not in body
    assert _flag(s, a.id) is None


def test_switch_turns_on_and_off(env):
    s, a, _p, _r = env
    r = _c(a).post("/settings/account/notifications", data={"notify_on": "1"})
    assert r.status_code == 303 and "saved=notify" in r.headers["location"]
    assert _flag(s, a.id) is not None
    assert 'name="notify_on" value="1" checked' in _c(a).get("/settings/account").text

    r = _c(a).post("/settings/account/notifications", data={})
    assert r.status_code == 303
    assert _flag(s, a.id) is None


def test_the_switch_off_still_reaches_the_ops_mailbox(env, monkeypatch):
    """2026-12-20: a finished scan never ends silently. With no Telegram bot in
    the environment the report goes to the ops mailbox whether or not the owner
    switched his own copy on."""
    s, a, p, run = env
    sent = []
    monkeypatch.setattr(notify.mailer, "send_email",
                        lambda *args, **kw: sent.append(args) or True)
    assert notify.notify_scan_done(s, run, base_url="https://x.test") is True
    assert [c[0] for c in sent] == [notify.NOTIFY_EMAIL]


def test_a_configured_bot_takes_the_report_instead_of_the_mailbox(env, monkeypatch):
    """Telegram stays open: put the two variables in the environment and the
    bot carries the message, with no code change and no duplicate email."""
    s, a, p, run = env
    sent = []
    monkeypatch.setattr(notify.mailer, "send_email",
                        lambda *args, **kw: sent.append(args) or True)
    monkeypatch.setattr(notify, "telegram_configured", lambda: True)
    monkeypatch.setattr(notify, "telegram_send", lambda text: True)
    assert notify.notify_scan_done(s, run, base_url="https://x.test") is True
    assert sent == []


def test_the_report_goes_out_with_the_counts_when_switched_on(env, monkeypatch):
    s, a, p, run = env
    s.add(UserFlag(user_id=a.id, key=notify.FLAG))
    s.commit()
    box = {}
    monkeypatch.setattr(notify.mailer, "send_email",
                        lambda to, subject, body: box.update(to=to, subject=subject, body=body) or True)
    assert notify.notify_scan_done(s, run, base_url="https://x.test") is True
    assert box["to"] == "a@x.test"
    assert "Total issues: 3" in box["body"]
    assert "إجمالي المشاكل: 3" in box["body"]
    assert f"https://x.test/projects/{p.id}/report" in box["body"]


def test_a_dead_mail_server_never_fails_the_scan(env, monkeypatch):
    s, a, p, run = env
    s.add(UserFlag(user_id=a.id, key=notify.FLAG))
    s.commit()

    def boom(*a_, **kw):
        raise RuntimeError("smtp down")

    monkeypatch.setattr(notify.mailer, "send_email", boom)
    assert notify.notify_scan_done(s, run, base_url="https://x.test") is False

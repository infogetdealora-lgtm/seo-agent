"""The report email: composed in both languages, and never sent by accident."""
import types

from app.core import notify


def _project():
    return types.SimpleNamespace(id=23, name="كوبوناتكم", base_url="https://couponatkom.com")


def test_both_languages_are_in_one_message():
    msg = notify.report_email(_project(), {"critical": 2, "high": 5},
                              scan_label="2026-12-06 14:05", base_url="https://x.test")
    assert "تقرير فحص كوبوناتكم" in msg["body"]
    assert "Zuhoor — scan report for كوبوناتكم" in msg["body"]
    assert "حرجة: 2" in msg["body"] and "Critical: 2" in msg["body"]
    assert "https://x.test/projects/23/report" in msg["body"]


def test_total_adds_every_severity():
    msg = notify.report_email(_project(), {"critical": 1, "high": 2, "medium": 3, "low": 4})
    assert msg["total"] == 10
    assert "إجمالي المشاكل: 10" in msg["body"]


def test_a_missing_or_bad_count_is_zero_not_a_crash():
    msg = notify.report_email(_project(), {"critical": "x", "high": None})
    assert msg["total"] == 0


def test_send_reports_a_failure_instead_of_raising(monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("smtp down")

    monkeypatch.setattr(notify.mailer, "send_email", boom)
    got = notify.send_report("a@b.c", _project(), {"critical": 1})
    assert got["sent"] is False and got["to"] == "a@b.c"


def test_send_uses_the_mailer_and_says_so(monkeypatch):
    seen = {}

    def fake(to, subject, body):
        seen.update({"to": to, "subject": subject, "body": body})
        return True

    monkeypatch.setattr(notify.mailer, "send_email", fake)
    got = notify.send_report("owner@site.test", _project(), {"high": 1})
    assert got["sent"] is True
    assert seen["to"] == "owner@site.test"
    assert "Zuhoor scan report" in seen["subject"]

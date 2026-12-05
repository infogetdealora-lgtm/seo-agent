"""The measured lines have to reach the host's log screen.

The "ai stream ... first= chars= chunks= finish=" line is how the live build is
measured, but nothing configured a handler or level for our own loggers, so it
was written to a WARNING-level root with no handler and never appeared on the
host (live, 2026-12-05).
"""
import logging


def test_zuhoor_logger_is_configured_for_info():
    import app.main  # noqa: F401 - importing the app configures logging

    log = logging.getLogger("zuhoor")
    assert log.level == logging.INFO
    assert log.handlers, "no handler: INFO lines would be dropped"
    assert log.handlers[0].level in (logging.NOTSET, logging.INFO)

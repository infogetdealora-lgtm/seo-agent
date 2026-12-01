"""Rajab review fixes: Cairo date formatting, platform display names,
i18n keys for the new UI strings."""
import datetime as dt
from app.web.routes import make_fmt_dt, platform_name
from app import i18n


def test_platform_name_mapping():
    assert platform_name("wordpress") == "WordPress"
    assert platform_name("woocommerce") == "WooCommerce"
    assert platform_name("unknown") == "unknown"


def test_fmt_dt_converts_to_cairo():
    fmt = make_fmt_dt("en")
    # 21:17 UTC in December is 23:17 in Cairo (UTC+2)
    d = dt.datetime(2026, 12, 1, 21, 17, 52, 975963)
    out = fmt(d)
    assert "2026-12-01 23:17" in out
    assert "975963" not in out  # no microseconds


def test_fmt_dt_handles_none():
    assert make_fmt_dt("ar")(None) == ""


def test_new_i18n_keys_both_catalogs():
    for key in ("projects.not_found", "project.settings", "project.delete",
                "project.crawl_progress", "issues.pending",
                "dash.lowdata.title", "dash.lowdata.note", "time.tz"):
        assert i18n.t(key, "ar") != key
        assert i18n.t(key, "en") != key

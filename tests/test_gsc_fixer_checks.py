"""Item 11 -> the seven Search Console checks.

The point of these tests is the split the panel depends on: which checks the
API can fix (a sitemap submission, a wider grant) and which only the site owner
can change. A check that cannot be judged must say so, never report ok.
"""
import datetime as dt

from app.core.gsc import fixer

PROP = "https://shop.test/"
SCOPES_WRITE = "openid email https://www.googleapis.com/auth/webmasters"
SCOPES_READ = "openid email https://www.googleapis.com/auth/webmasters.readonly"


def _probes(**over):
    base = {"https": {"status": 200},
            "http": {"status": 301, "redirects_to_https": True},
            "www": {"status": 301, "same_host_after_redirect": True}}
    base.update(over)
    return base


def _robots(**over):
    base = {"status": 200, "blocks_all": False,
            "sitemaps": ["https://shop.test/sitemap.xml"]}
    base.update(over)
    return base


def test_a_healthy_property_passes_all_seven():
    checks = fixer.run_all(
        property_url=PROP, sites=[PROP], probes=_probes(), robots=_robots(),
        sitemaps=[{"path": "https://shop.test/sitemap.xml"}], scopes=SCOPES_WRITE,
        last_sync_at=dt.date.today(), sync_rows=120)
    assert [c["key"] for c in checks] == list(fixer.CHECK_KEYS)
    assert all(c["status"] == fixer.OK for c in checks), checks
    assert fixer.summarise(checks) == {"total": 7, "ok": 7, "warn": 0, "fail": 0,
                                       "auto_fixable": []}


def test_a_property_missing_from_the_account_fails_and_is_manual():
    c = fixer.check_ownership(PROP, ["https://other.test/"])
    assert c["status"] == fixer.FAIL and c["fix"] == "manual"
    assert c["facts"]["property"] == PROP


def test_trailing_slashes_do_not_make_a_property_look_missing():
    assert fixer.check_ownership("https://shop.test", ["https://shop.test/"])["status"] == fixer.OK


def test_coverage_fails_when_http_does_not_reach_https():
    c = fixer.check_coverage(PROP, _probes(http={"status": 200, "redirects_to_https": False}))
    assert c["status"] == fixer.FAIL and c["facts"]["http_ok"] is False


def test_an_unprobed_site_is_warned_not_passed():
    assert fixer.check_coverage(PROP, None)["status"] == fixer.WARN


def test_a_domain_property_needs_no_verification_file():
    c = fixer.check_verification("sc-domain:shop.test", None)
    assert c["status"] == fixer.OK and c["facts"]["kind"] == "domain"


def test_an_http_property_is_a_verification_failure():
    c = fixer.check_verification("http://shop.test/", _probes())
    assert c["status"] == fixer.FAIL and c["facts"]["reason"] == "property_is_http"


def test_a_sitemap_robots_declares_but_console_lacks_is_the_one_auto_fix():
    c = fixer.check_sitemap([], ["https://shop.test/sitemap.xml"])
    assert c["status"] == fixer.WARN and c["fix"] == "auto"
    assert c["facts"]["missing"] == ["https://shop.test/sitemap.xml"]


def test_no_sitemap_anywhere_fails_and_is_manual():
    c = fixer.check_sitemap([], [])
    assert c["status"] == fixer.FAIL and c["fix"] == "manual"


def test_robots_blocking_the_whole_site_is_a_failure():
    assert fixer.check_robots(_robots(blocks_all=True))["status"] == fixer.FAIL
    assert fixer.check_robots(_robots(status=404))["status"] == fixer.FAIL


def test_robots_without_a_sitemap_line_is_a_warning():
    c = fixer.check_robots(_robots(sitemaps=[]))
    assert c["status"] == fixer.WARN and c["facts"]["reason"] == "no_sitemap_line"


def test_a_read_only_grant_is_the_second_auto_fix():
    c = fixer.check_permission(SCOPES_READ)
    assert c["status"] == fixer.WARN and c["fix"] == "auto"
    assert fixer.check_permission(SCOPES_WRITE)["status"] == fixer.OK


def test_sync_is_judged_on_our_own_record():
    today = dt.date(2026, 12, 7)
    assert fixer.check_sync(dt.date(2026, 12, 5), 40, today=today)["status"] == fixer.OK
    stale = fixer.check_sync(dt.date(2026, 11, 1), 40, today=today)
    assert stale["status"] == fixer.WARN and stale["facts"]["reason"] == "stale"
    empty = fixer.check_sync(dt.date(2026, 12, 6), 0, today=today)
    assert empty["facts"]["reason"] == "empty"
    assert fixer.check_sync(None, None, today=today)["status"] == fixer.FAIL


def test_the_summary_names_exactly_the_auto_fixable_checks():
    checks = fixer.run_all(property_url=PROP, sites=[PROP], probes=_probes(),
                           robots=_robots(),
                           sitemaps=[], scopes=SCOPES_READ,
                           last_sync_at=dt.date.today(), sync_rows=10)
    summary = fixer.summarise(checks)
    assert summary["auto_fixable"] == ["sitemap", "permission"]
    assert summary["total"] == 7 and summary["ok"] < 7

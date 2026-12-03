from types import SimpleNamespace as NS
from app.core.reports.report import build_report, health_score


def test_health_formula():
    assert health_score({}) == 100
    # 100 pages, one critical issue (weight 10) -> w = 0.1 -> 98
    assert health_score({"critical": 1}, 100) == 98
    # 10 pages, one critical -> w = 1.0 -> 100*6/7 = 86
    assert health_score({"critical": 1}, 10) == 86
    # half point: 6 weighted points per page is exactly 50
    assert health_score({"medium": 3}, 1) == 50
    assert health_score({"high": 6, "low": 0}, 5) == 50


def test_health_has_no_caps_and_never_hits_zero():
    """Adding issues must always lower the score (the old caps let it rise)."""
    few = health_score({"medium": 50}, 100)
    many = health_score({"medium": 500}, 100)
    more = health_score({"medium": 5000}, 100)
    assert few > many > more
    assert more > 0
    # 2193 issues on 500 pages (the Kuwait run) stays a real number, not zero
    kuwait = health_score({"medium": 1253, "low": 940}, 500)
    assert 30 < kuwait < 60


def test_health_is_page_normalised():
    """Same density, different site size: the score matches."""
    assert health_score({"medium": 40}, 100) == health_score({"medium": 200}, 500)


def test_report_rtl_arabic():
    project = NS(name="كوبوناتكم", base_url="https://couponatkom.com")
    run = NS(id=1)
    issue = NS(check_id="title_missing", severity="high",
               details={"url": "https://couponatkom.com/noon"})
    check_pages = [(issue, NS(url="https://couponatkom.com/noon"))]
    html = build_report(project, run, check_pages, {"new": [], "fixed": []}, lang="ar")
    assert 'dir="rtl"' in html
    assert "تقرير الفحص التقني" in html
    assert "كوبوناتكم" in html
    assert "عنوان مفقود" in html
    assert "لا يعد بترتيب" in html  # no ranking promises


def test_report_english_ltr():
    project = NS(name="Shop", base_url="https://x.com")
    run = NS(id=1)
    html = build_report(project, run, [], {"new": [], "fixed": []}, lang="en")
    assert 'dir="ltr"' in html
    assert "Technical Audit Report" in html

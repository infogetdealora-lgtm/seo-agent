from types import SimpleNamespace as NS
from app.core.reports.report import build_report, health_score


def test_health_formula():
    assert health_score({}) == 100
    assert health_score({"critical": 1}) == 90
    assert health_score({"critical": 100}) == 60  # cap 40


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

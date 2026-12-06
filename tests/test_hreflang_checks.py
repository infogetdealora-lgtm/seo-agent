"""hreflang: x-default coverage and the cannot-tell case."""
import os
import sys
from types import SimpleNamespace

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.core.audit.base import Ctx  # noqa: E402
from app.core.audit.checks import hreflang  # noqa: E402
from app.core.reports.categories import CATEGORY_OF, LINKS  # noqa: E402

BASE = "https://example.com"


def page(path, *, lang="en", hreflangs=None, pid=None):
    return SimpleNamespace(id=pid if pid is not None else abs(hash(path)) % 10_000,
                           url=BASE + path, status_code=200, lang=lang,
                           schema_json={"hreflangs": hreflangs or []})


def ctx(pages):
    return Ctx(pages=pages, all_pages=pages, base_url=BASE, settings=None)


def ids(issues):
    return sorted(i["check_id"] for i in issues)


def test_two_locales_without_x_default_are_flagged():
    p = page("/en", hreflangs=[
        {"hreflang": "en", "href": BASE + "/en"},
        {"hreflang": "ar", "href": BASE + "/ar"},
    ])
    ar = page("/ar", lang="ar", hreflangs=[
        {"hreflang": "en", "href": BASE + "/en"},
        {"hreflang": "ar", "href": BASE + "/ar"},
    ])
    assert "hreflang_no_xdefault" in ids(hreflang.run(ctx([p, ar])))


def test_x_default_satisfies_the_rule():
    hre = [{"hreflang": "en", "href": BASE + "/en"},
           {"hreflang": "ar", "href": BASE + "/ar"},
           {"hreflang": "x-default", "href": BASE + "/en"}]
    p = page("/en", hreflangs=hre)
    ar = page("/ar", lang="ar", hreflangs=hre)
    issues = ids(hreflang.run(ctx([p, ar])))
    assert "hreflang_no_xdefault" not in issues


def test_a_multilingual_site_with_no_hreflang_is_unknown_not_wrong():
    pages = [page("/en", lang="en"), page("/ar", lang="ar")]
    issues = ids(hreflang.run(ctx(pages)))
    assert "hreflang_unknown" in issues
    assert "hreflang_no_xdefault" not in issues


def test_a_single_language_site_gets_no_hreflang_finding():
    pages = [page("/a", lang="en"), page("/b", lang="en")]
    assert ids(hreflang.run(ctx(pages))) == []


def test_hreflang_checks_have_a_report_category():
    for check_id in ("hreflang_no_xdefault", "hreflang_unknown"):
        assert CATEGORY_OF.get(check_id) == LINKS, check_id


def test_duplicate_hreflang_code_is_flagged():
    """R12, R91, R266 -> hreflang_duplicate: the same language code declared
    twice on one page (two English targets, say) is not a valid declaration."""
    dup = [{"hreflang": "en", "href": BASE + "/en"},
           {"hreflang": "en", "href": BASE + "/en-gb"},
           {"hreflang": "x-default", "href": BASE + "/en"}]
    assert "hreflang_duplicate" in ids(hreflang.run(ctx([page("/en", hreflangs=dup)])))
    clean = [{"hreflang": "en", "href": BASE + "/en"},
             {"hreflang": "ar", "href": BASE + "/ar"},
             {"hreflang": "x-default", "href": BASE + "/en"}]
    assert "hreflang_duplicate" not in ids(hreflang.run(ctx([page("/en", hreflangs=clean)])))

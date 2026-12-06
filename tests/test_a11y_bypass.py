"""R220/R221 (WCAG 2.4.1): a way past the repeated navigation.

Measured from the HTML the crawl already stores: a skip link, a main
landmark, or neither over a page full of repeated links.
"""
from types import SimpleNamespace as NS

from app.core.audit.base import Ctx, REGISTRY
from app.core.audit import checks  # noqa: F401  (registers)
from app.core.crawler.extract import extract_page

BASE = "https://example.com"


def page(id=1, url=BASE + "/", **kw):
    base = dict(id=id, url=url, status_code=200, title="t", meta_description="d",
                h1="h", h1_count=1, canonical=url, robots_meta="index",
                word_count=300, lang="ar", load_ms=100, schema_json={},
                internal_links=[], images_without_alt=0, content_hash=f"h{id}",
                shingles=[], from_sitemap=False, redirect_chain=[],
                js_rendered=False, extras={})
    base.update(kw)
    return NS(**base)


def ctx(pages):
    return Ctx(pages=[p for p in pages if p.status_code == 200], all_pages=pages,
               base_url=BASE, settings=None)


def run(c):
    return REGISTRY["skip_link_missing"].issues(c)


def nav_page(*, skip=False, main=False, links=14):
    anchors = "".join(f'<a href="/p{i}">صفحة {i}</a>' for i in range(links))
    lead = '<a href="#main">تخطي إلى المحتوى</a>' if skip else ""
    body = "<main><p>محتوى</p></main>" if main else "<div><p>محتوى</p></div>"
    return (f"<html><head><title>t</title></head><body>{lead}"
            f"<nav>{anchors}</nav>{body}</body></html>")


def test_extract_reads_the_skip_link_and_the_landmark():
    got = extract_page(nav_page(skip=True, main=True), BASE + "/", BASE)["extras"]["a11y"]
    assert got["skip_link"] is True and got["main"] is True and got["nav"] is True
    assert got["links"] == 15          # the skip link plus fourteen nav links
    plain = extract_page(nav_page(), BASE + "/", BASE)["extras"]["a11y"]
    assert plain["skip_link"] is False and plain["main"] is False


def test_long_navigation_with_no_way_past_it_is_a_finding():
    html = nav_page()
    got = extract_page(html, BASE + "/", BASE)
    out = run(ctx([page(1, extras={"a11y": got["extras"]["a11y"]})]))
    assert len(out) == 1
    assert out[0]["severity"] == "medium"
    assert out[0]["details"]["links"] == 14 and out[0]["details"]["nav"] is True


def test_a_main_landmark_is_enough():
    got = extract_page(nav_page(main=True), BASE + "/", BASE)
    assert run(ctx([page(1, extras={"a11y": got["extras"]["a11y"]})])) == []


def test_a_skip_link_is_enough():
    got = extract_page(nav_page(skip=True), BASE + "/", BASE)
    assert run(ctx([page(1, extras={"a11y": got["extras"]["a11y"]})])) == []


def test_a_page_with_no_repeated_block_is_not_flagged():
    got = extract_page(nav_page(links=3), BASE + "/", BASE)
    assert run(ctx([page(1, extras={"a11y": got["extras"]["a11y"]})])) == []


def test_a_page_without_the_measurement_is_not_guessed():
    assert run(ctx([page(1, extras={})])) == []


def test_heading_levels_are_recorded_in_order():
    html = ("<html><body><h1>عنوان</h1><h2>فرعي</h2><h3>أصغر</h3>"
            "<h2>فرعي 2</h2></body></html>")
    got = extract_page(html, BASE + "/", BASE)["extras"]["a11y"]
    assert got["heading_levels"] == [1, 2, 3, 2]


def test_a_heading_jump_is_a_finding():
    """R222/R223: h1 then h3 is a structure only the eye sees."""
    html = "<html><body><h1>عنوان</h1><h3>قافز</h3></body></html>"
    got = extract_page(html, BASE + "/", BASE)
    out = REGISTRY["heading_level_skipped"].issues(
        ctx([page(1, extras={"a11y": got["extras"]["a11y"]})]))
    assert len(out) == 1
    assert out[0]["details"]["from"] == 1 and out[0]["details"]["to"] == 3
    assert out[0]["severity"] == "low"


def test_sequential_headings_raise_nothing():
    html = "<html><body><h1>عنوان</h1><h2>فرعي</h2><h3>أصغر</h3></body></html>"
    got = extract_page(html, BASE + "/", BASE)
    assert REGISTRY["heading_level_skipped"].issues(
        ctx([page(1, extras={"a11y": got["extras"]["a11y"]})])) == []

import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from types import SimpleNamespace as NS
from app.core.audit.base import Ctx, REGISTRY
from app.core.audit import checks  # noqa
from app.core.audit.checks import arabic_links as al


def page(id=1, url="https://example.com/", **kw):
    base = dict(id=id, url=url, final_url=url, status_code=200, title="t",
                meta_description="m", h1="h", h1_count=1, canonical=url,
                robots_meta="index", word_count=400, lang="en", load_ms=500,
                schema_json={"items": [], "valid": True, "hreflangs": [],
                             "mixed_content": False},
                internal_links=[], images_without_alt=0, content_hash=f"h{id}",
                shingles=[], from_sitemap=False, redirect_chain=[],
                js_rendered=False)
    base.update(kw)
    return NS(**base)


def ctx_for(pages):
    return Ctx(pages=[p for p in pages if p.status_code == 200], all_pages=pages,
               base_url="https://example.com", settings=None)


def run(cid, ctx):
    return REGISTRY[cid].issues(ctx)


def no_probe(monkeypatch, mapping=None):
    monkeypatch.setattr(al.linkprobe, "probe_targets",
                        lambda urls, **kw: (mapping or {}))


def test_no_arabic_links_no_issues(monkeypatch):
    en = page(1, "https://example.com/en/page/",
              internal_links=["https://example.com/en/other/"])
    other = page(2, "https://example.com/en/other/")
    no_probe(monkeypatch)
    c = ctx_for([en, other])
    assert run("arabic_link_dead", c) == []
    assert run("arabic_slug_mismatch", c) == []
    assert run("internal_broken_link", c) == []


def test_dead_arabic_link_on_en_page(monkeypatch):
    target = "https://example.com/store/متجر-مقطوع/"
    en = page(1, "https://example.com/en/store/shop/",
              internal_links=[target])
    dead = page(2, target, final_url=None, status_code=404, canonical=None)
    no_probe(monkeypatch)
    c = ctx_for([en, dead])
    dead_issues = run("arabic_link_dead", c)
    assert len(dead_issues) == 1
    d = dead_issues[0]["details"]
    assert d["source"] == "https://example.com/en/store/shop/"
    assert d["http_status"] == 404
    # check B must NOT double-report a pair already flagged by check A
    assert run("internal_broken_link", c) == []


def test_arabic_link_only_flagged_from_en(monkeypatch):
    """Same dead Arabic link on an ARABIC page -> check B only, not check A."""
    target = "https://example.com/store/متجر-مقطوع/"
    ar = page(1, "https://example.com/store/مصدر/",
              internal_links=[target])
    dead = page(2, target, final_url=None, status_code=404, canonical=None)
    no_probe(monkeypatch)
    c = ctx_for([ar, dead])
    assert run("arabic_link_dead", c) == []
    assert len(run("internal_broken_link", c)) == 1


def test_slug_mismatch_vs_canonical(monkeypatch):
    shown = "https://example.com/store/كولومبيا-السعودية-المقطوع/"
    real = page(2, "https://example.com/store/كولومبيا-السعودية/",
                canonical="https://example.com/store/كولومبيا-السعودية/")
    # the link as found is a *different* normalized URL that 200s with its own canonical
    shown_pg = page(3, shown, canonical="https://example.com/store/كولومبيا-السعودية/")
    en = page(1, "https://example.com/en/store/columbia/", internal_links=[shown])
    no_probe(monkeypatch)
    c = ctx_for([en, shown_pg, real])
    mism = run("arabic_slug_mismatch", c)
    assert len(mism) == 1
    assert mism[0]["details"]["expected"] == "https://example.com/store/كولومبيا-السعودية/"


def test_hreflang_ar_takes_precedence(monkeypatch):
    href_ar = "https://example.com/store/كولومبيا-السعودية/"
    en = page(1, "https://example.com/en/store/columbia/",
              schema_json={"items": [], "valid": True,
                           "hreflangs": [{"hreflang": "ar", "href": href_ar}],
                           "mixed_content": False},
              internal_links=["https://example.com/store/كولومبيا-السعودية/"])
    no_probe(monkeypatch)
    c = ctx_for([en])
    assert run("arabic_slug_mismatch", c) == []  # matches hreflang exactly


def test_percent_encoding_normalized(monkeypatch):
    enc = "https://example.com/store/%D9%83%D9%88%D9%84%D9%88%D9%85%D8%A8%D9%8A%D8%A7/"
    en = page(1, "https://example.com/en/x/", internal_links=[enc])
    no_probe(monkeypatch, {enc.rstrip('/'): None})
    # target not crawled; probe says 200 with decoded canonical identical
    dec = "https://example.com/store/كولومبيا/"
    monkeypatch.setattr(al.linkprobe, "probe_targets",
                        lambda urls, **kw: {enc: {"status": 200, "final_url": enc,
                                                  "canonical": enc, "unverified": False}})
    c = ctx_for([en])
    assert run("arabic_slug_mismatch", c) == []


def test_redirect_reference_and_match(monkeypatch):
    shown = "https://example.com/store/قديم/"
    landing = "https://example.com/store/قديم/"  # 301 to same normalized path
    redir = page(2, shown, final_url=None, status_code=301, canonical=None,
                 redirect_chain=[{"url": shown, "status": 301},
                                 {"url": landing, "status": 200}])
    en = page(1, "https://example.com/en/x/", internal_links=[shown])
    no_probe(monkeypatch)
    c = ctx_for([en, redir])
    assert run("arabic_slug_mismatch", c) == []


def test_internal_broken_link_records_source(monkeypatch):
    t = "https://example.com/gone/"
    p1 = page(1, "https://example.com/a/", internal_links=[t])
    p2 = page(2, "https://example.com/b/", internal_links=[t])
    dead = page(3, t, final_url=None, status_code=410, canonical=None)
    no_probe(monkeypatch)
    c = ctx_for([p1, p2, dead])
    issues = run("internal_broken_link", c)
    assert len(issues) == 2  # one per source page
    assert {i["details"]["source"] for i in issues} == {
        "https://example.com/a/", "https://example.com/b/"}


def test_probe_unverified_not_404(monkeypatch):
    t = "https://example.com/maybe/"
    p1 = page(1, "https://example.com/a/", internal_links=[t])
    monkeypatch.setattr(al.linkprobe, "probe_targets",
                        lambda urls, **kw: {t: {"status": None, "final_url": None,
                                                "canonical": None, "unverified": True}})
    c = ctx_for([p1])
    # Parent, 2026-12-08: a target the probe cannot judge is NOT a problem.
    # It never becomes an issue row in either check.
    assert run("internal_broken_link", c) == []
    assert run("link_unverified", c) == []


def test_probe_dead_target_found(monkeypatch):
    t = "https://example.com/missing-page/"
    p1 = page(1, "https://example.com/a/", internal_links=[t])
    monkeypatch.setattr(al.linkprobe, "probe_targets",
                        lambda urls, **kw: {t: {"status": 404, "final_url": None,
                                                "canonical": None, "unverified": False}})
    c = ctx_for([p1])
    issues = run("internal_broken_link", c)
    assert len(issues) == 1 and issues[0]["details"]["http_status"] == 404


def test_check_registered_count():
    for cid in ("internal_broken_link", "arabic_link_dead",
                "arabic_slug_mismatch", "link_unverified"):
        assert cid in REGISTRY


def test_absolute_canonical_vs_relative_link(monkeypatch):
    """Kareem note 6: a canonical stored absolute must match a link found in
    relative form — the slug compare normalizes scheme/host away."""
    target = page(2, "https://example.com/store/كولومبيا/",
                  canonical="https://example.com/store/كولومبيا/")
    en = page(1, "https://example.com/en/x/", internal_links=["/store/كولومبيا/"])
    no_probe(monkeypatch)
    c = ctx_for([en, target])
    assert run("arabic_slug_mismatch", c) == []


def test_probe_rotation_changes_sample(monkeypatch):
    seen_orders = []

    def spy(urls, **kw):
        seen_orders.append(kw.get("rotate_key"))
        return {}

    monkeypatch.setattr(al.linkprobe, "probe_targets", spy)
    t = "https://example.com/uncrawled/"
    p1 = page(1, "https://example.com/a/", internal_links=[t])
    p1.crawl_run_id = 7
    c = ctx_for([p1])
    run("internal_broken_link", c)
    assert seen_orders == [7]


def test_unverified_never_becomes_rows(monkeypatch):
    """Parent, 2026-12-08: 50 rows of "unverified" bury the real 404s, so an
    unjudged target produces no row at all — not even a capped batch."""
    links = [f"https://example.com/u{i}/" for i in range(60)]
    p1 = page(1, "https://example.com/a/", internal_links=links)
    monkeypatch.setattr(al.linkprobe, "probe_targets",
                        lambda urls, **kw: {u: {"status": None, "final_url": None,
                                                "canonical": None, "unverified": True}
                                            for u in urls})
    c = ctx_for([p1])
    assert run("link_unverified", c) == []


def test_trailing_slash_variants_counted_once(monkeypatch):
    """Kareem 2026-12-02: /x and /x/ are one target; linked from the same
    page in both forms must yield ONE verdict, not two."""
    t1, t2 = "https://example.com/gone", "https://example.com/gone/"
    p1 = page(1, "https://example.com/a/", internal_links=[t1, t2])
    seen = {}
    def fake(urls, **kw):
        seen["urls"] = set(urls)
        return {u: {"status": 404, "final_url": None, "canonical": None,
                    "unverified": False} for u in urls}
    monkeypatch.setattr(al.linkprobe, "probe_targets", fake)
    issues = run("internal_broken_link", ctx_for([p1]))
    assert len(issues) == 1
    assert len(seen["urls"]) == 1  # probed once, not per variant


def test_slash_variant_sources_linking_same_dead_target_counted_once(monkeypatch):
    """Kareem: crawler stored /en/x and /en/x/ as two pages; both link the
    same dead target -> ONE verdict (keyed by folded source, not page id)."""
    t = "https://example.com/gone"
    p1 = page(1, "https://example.com/en/x", internal_links=[t])
    p2 = page(2, "https://example.com/en/x/", internal_links=[t])
    monkeypatch.setattr(al.linkprobe, "probe_targets",
                        lambda urls, **kw: {u: {"status": 404, "final_url": None,
                                                "canonical": None, "unverified": False}
                                            for u in urls})
    issues = run("internal_broken_link", ctx_for([p1, p2]))
    assert len(issues) == 1

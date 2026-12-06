from types import SimpleNamespace as NS
from app.core.audit.base import Ctx, REGISTRY
from app.core.audit import checks  # noqa


def page(id=1, url="https://example.com/", **kw):
    base = dict(id=id, url=url, final_url=url, status_code=200, title="عنوان الصفحة",
                meta_description="وصف ميتا طويل كفاية عشان يعدي الفحص " * 2,
                h1="H1", h1_count=1, canonical=url, robots_meta="index",
                word_count=400, lang="ar", load_ms=500,
                schema_json={"items": [], "valid": True, "hreflangs": [],
                             "mixed_content": False},
                internal_links=[], images_without_alt=0, content_hash=f"h{id}",
                shingles=[f"s{id}{i}" for i in range(10)], from_sitemap=False,
                redirect_chain=[], js_rendered=False)
    base.update(kw)
    return NS(**base)


def ctx_for(pages):
    allp = pages
    return Ctx(pages=[p for p in allp if p.status_code == 200], all_pages=allp,
               base_url="https://example.com", settings=None)


def run(cid, ctx):
    return REGISTRY[cid].issues(ctx)


def test_title_missing_and_duplicate():
    c = ctx_for([page(1, title=None), page(2, url="https://example.com/a"),
                 page(3, url="https://example.com/b")])
    assert len(run("title_missing", c)) == 1
    assert len(run("title_duplicate", c)) == 2


def test_title_too_long():
    c = ctx_for([page(1, title="عنوان طويل جداً " * 30)])
    assert len(run("title_too_long", c)) == 1


def test_meta_missing_and_duplicate():
    md = "نفس الوصف بالظبط على صفحتين مختلفتين تماماً"
    c = ctx_for([page(1, meta_description=None),
                 page(2, url="https://example.com/a", meta_description=md),
                 page(3, url="https://example.com/b", meta_description=md)])
    assert len(run("meta_missing", c)) == 1
    assert len(run("meta_duplicate", c)) == 2


def test_h1():
    c = ctx_for([page(1, h1=None, h1_count=0),
                 page(2, url="https://example.com/a", h1_count=3)])
    assert len(run("h1_missing", c)) == 1
    assert len(run("h1_multiple", c)) == 1


def test_canonical_missing():
    c = ctx_for([page(1, canonical=None)])
    assert len(run("canonical_missing", c)) == 1


def test_noindex_in_sitemap():
    c = ctx_for([page(1, robots_meta="noindex", from_sitemap=True)])
    assert len(run("noindex_in_sitemap", c)) == 1


def test_orphan():
    p1 = page(1, internal_links=[])
    p2 = page(2, url="https://example.com/orphan", internal_links=[])
    c = ctx_for([p1, p2])
    assert any(i["details"]["url"].endswith("orphan") for i in run("orphan_page", c))


def test_duplicates_and_near():
    sh = [f"x{i}" for i in range(20)]
    p1 = page(1, content_hash="same", shingles=sh)
    p2 = page(2, url="https://example.com/dup", content_hash="same", shingles=sh)
    p3 = page(3, url="https://example.com/near", content_hash="diff", shingles=sh)
    c = ctx_for([p1, p2, p3])
    assert len(run("duplicate_content", c)) == 2
    near = run("near_duplicate", c)
    assert any(i["details"]["url"].endswith("near") for i in near)


def test_images_alt():
    c = ctx_for([page(1, images_without_alt=4)])
    assert run("images_without_alt", c)[0]["details"]["count"] == 4


def test_schema_invalid():
    c = ctx_for([page(1, schema_json={"items": [{"__invalid__": "{"}], "valid": False,
                                      "hreflangs": [], "mixed_content": False})])
    assert len(run("schema_invalid", c)) == 1


def test_hreflang_reciprocal():
    p1 = page(1, schema_json={"items": [], "valid": True,
                              "hreflangs": [{"hreflang": "en",
                                             "href": "https://example.com/en"}],
                              "mixed_content": False})
    p2 = page(2, url="https://example.com/en")
    c = ctx_for([p1, p2])
    assert len(run("hreflang_not_reciprocal", c)) == 1


def test_mixed_content():
    c = ctx_for([page(1, schema_json={"items": [], "valid": True, "hreflangs": [],
                                      "mixed_content": True})])
    assert len(run("mixed_content", c)) == 1


def test_slow_and_thin():
    c = ctx_for([page(1, load_ms=5200, word_count=40)])
    assert len(run("slow_page", c)) == 1
    assert len(run("thin_page", c)) == 1


def test_check_count():
    assert len(REGISTRY) >= 15


def test_canonical_conflict():
    p1 = page(1, canonical="https://example.com/a")
    p2 = page(2, url="https://example.com/a", canonical="https://example.com/b")
    c = ctx_for([p1, p2])
    assert len(run("canonical_conflict", c)) == 1


def test_near_duplicate_two_tier_bands():
    """Hossam's ruling: detection at 0.80, >=0.90 is 'action' (high),
    0.80-0.90 is 'review' (medium)."""
    from app.core.audit.checks.duplicates import run, NEAR_DUP_THRESHOLD, NEAR_DUP_ACTION
    from app.db.models import Page

    class Ctx:
        ok_pages = []

    def page(i, shingles):
        p = Page(crawl_run_id=1, url=f"https://t.test/{i}", status_code=200,
                 word_count=100)
        p.content_hash = f"h{i}"
        p.shingles = shingles
        return p

    # pair at ~0.857 (6/7) -> review band; pair at 0.95 -> action band
    a = page(1, [f"s{i}" for i in range(20)])
    b = page(2, [f"s{i}" for i in range(18)] + [f"x{i}" for i in range(2)])  # 18/22 = 0.818
    c = page(3, [f"s{i}" for i in range(19)] + ["y0"])  # 19/20 shared with a
    ctx = Ctx()
    ctx.ok_pages = [a, b, c]
    out = [o for o in run(ctx) if o["check_id"] == "near_duplicate"]
    bands = {(o["details"]["url"], o["details"]["band"], o["severity"]) for o in out}
    j_ab = 18 / 22
    j_ac = 19 / 21
    assert NEAR_DUP_THRESHOLD <= j_ab < NEAR_DUP_ACTION <= j_ac
    assert ("https://t.test/2", "review", "medium") in bands
    assert ("https://t.test/3", "action", "high") in bands


def test_schema_missing_and_generic_only():
    c = ctx_for([
        page(1),  # no JSON-LD at all
        page(2, url="https://example.com/b",
             schema_json={"items": [{"@type": "WebSite"}], "valid": True,
                          "hreflangs": [], "mixed_content": False}),
        page(3, url="https://example.com/c",
             schema_json={"items": [{"@type": "Physician"}], "valid": True,
                          "hreflangs": [], "mixed_content": False}),
        page(4, url="https://example.com/d",
             schema_json={"items": [{"@graph": [{"@type": "BookStore"}]}], "valid": True,
                          "hreflangs": [], "mixed_content": False}),
        page(5, url="https://example.com/e",
             schema_json={"items": [{"__invalid__": "{"}], "valid": False,
                          "hreflangs": [], "mixed_content": False}),
    ])
    assert {i["page_id"] for i in run("schema_missing", c)} == {1, 5}
    assert {i["page_id"] for i in run("schema_generic_only", c)} == {2}


def test_deep_page_flags_only_pages_beyond_three_clicks():
    u = lambda n: f"https://example.com/{n}"
    pages = [page(1, "https://example.com/", internal_links=[u("a")]),
             page(2, u("a"), internal_links=[u("b")]),
             page(3, u("b"), internal_links=[u("c")]),
             page(4, u("c"), internal_links=[u("d")]),
             page(5, u("d"), internal_links=[]),
             page(6, u("lonely"), internal_links=[])]
    out = run("deep_page", ctx_for(pages))
    assert [i["details"]["url"] for i in out] == [u("d")]
    assert out[0]["details"]["depth"] == 4


def test_title_length_message_is_guidance_not_a_google_rule():
    c = REGISTRY["title_too_long"]
    assert "580" not in c.fix_ar and "580" not in c.explain_ar
    assert "إرشاد" in c.fix_ar
    assert "no official character limit" in c.explain_en


def test_meta_too_long_is_a_pixel_width_not_a_character_count():
    """R07 -> meta_too_long. The limit is 920px (docs/ASSUMPTIONS.md), so the
    same character count can pass in latin and fail in Arabic."""
    from app.core.audit.textwidth import META_PX_LIMIT
    wide = "وصفا " * 30         # 150 chars, 1050px: Arabic glyphs are ~8px each
    narrow = "abcd " * 30       # 150 chars, 810px: latin is ~6px each
    assert len(wide) == len(narrow) == 150
    out = run("meta_too_long", ctx_for([page(1, meta_description=wide)]))
    assert len(out) == 1
    assert out[0]["details"]["px"] > META_PX_LIMIT
    assert out[0]["details"]["limit"] == META_PX_LIMIT
    assert run("meta_too_long", ctx_for([page(1, meta_description=narrow)])) == []


def test_meta_too_short_boundary_is_fifty_characters():
    """R07 -> meta_too_short: under 50 characters, and a long one is never
    also called short (the two are one measurement, not two)."""
    assert len(run("meta_too_short", ctx_for([page(1, meta_description="أ" * 49)]))) == 1
    assert run("meta_too_short", ctx_for([page(1, meta_description="أ" * 50)])) == []
    long_md = "وصفا " * 30
    assert run("meta_too_short", ctx_for([page(1, meta_description=long_md)])) == []
    assert len(run("meta_too_long", ctx_for([page(1, meta_description=long_md)]))) == 1


def test_title_too_short_boundary_is_twenty_characters():
    """R06 -> title_too_short: a title under 20 characters wastes the result
    line; 20 is the edge, and a short title is not a long one."""
    short_title, ok_title = "كوبون خصم", "كوبونات نون اليوم 2026"
    assert len(short_title) < 20 <= len(ok_title)
    assert len(run("title_too_short", ctx_for([page(1, title=short_title)]))) == 1
    assert run("title_too_short", ctx_for([page(1, title=ok_title)])) == []
    assert run("title_too_long", ctx_for([page(1, title=ok_title)])) == []

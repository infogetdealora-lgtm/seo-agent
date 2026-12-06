"""Visual audit layer: the rules, and the browser measurements they read.

Every family is tested twice: a synthetic measurement proves the threshold,
and the last two tests run the real measurement script in a real browser on a
clean page (must report nothing) and on a page with one of each defect (must
report each one). False positives are the failure mode that matters, so the
clean-page test is the important one.
"""
import os
import sys

os.environ.setdefault("DATABASE_URL", "sqlite:////tmp/visual_test.db")
os.environ.setdefault("SECRET_KEY", "test-secret-key")

import pytest  # noqa: E402

from app.core.audit.base import REGISTRY  # noqa: E402
from app.core.reports.categories import CATEGORY_ORDER, category_of  # noqa: E402
from app.core.visual import checks as V  # noqa: E402
from app.core.visual import runner as R  # noqa: E402


def m(vw=390, els=None, texts=None, rows=None, palette=None, color_use=None,
      scroll_width=None):
    return {"vw": vw, "vh": 844, "scrollWidth": scroll_width if scroll_width is not None else vw,
            "els": els or [], "texts": texts or [], "rows": rows or [],
            "palette": palette or {"theme": None, "vars": []},
            "colorUse": color_use or {}}


def el(sel="div.x", r=(0, 0, 100, 20), p=-1, wpx=None, cw=None, sw=None,
       ox="visible", kids=0, scroll_anc=False, transformed=False):
    return {"sel": sel, "tag": "div", "p": p, "r": list(r), "wpx": wpx,
            "cw": cw if cw is not None else (r[2] if r else 0),
            "sw": sw if sw is not None else (r[2] if r else 0),
            "sh": r[3] if r else 0, "ch": r[3] if r else 0,
            "ox": ox, "oy": "visible", "disp": "block", "ell": False,
            "nowrap": False, "clamp": None, "kids": kids,
            "scrollAnc": scroll_anc, "transformed": transformed}


def txt(sel="p.x", color="#888888", bg="#ffffff", fs=16, fw=400, link=False,
        deco="none", pcolor=None, placeholder=False, clip=None, chars=40,
        measurable=True):
    return {"sel": sel, "tag": "p", "text": "نص تجريبي", "fs": fs, "fw": fw,
            "color": color, "bg": bg, "measurable": measurable, "link": link,
            "inLink": link, "inButton": False, "deco": deco, "pcolor": pcolor,
            "placeholder": placeholder, "area": 400, "chars": chars, "clip": clip}


def ids(found):
    return [f["check_id"] for f in found]


# ------------------------------------------------------------------ registry
def test_every_visual_check_is_registered_and_readable():
    assert len(V.VISUAL_IDS) == 20
    for cid in V.VISUAL_IDS:
        check = REGISTRY[cid]
        assert check.title_ar and check.title_en
        assert check.explain_ar and check.explain_en
        assert check.fix_ar and check.fix_en
        assert check.severity in ("critical", "high", "medium", "low", "info")
        # the HTML audit loop must never call a browser check
        assert check.run(None) == []


def test_every_visual_check_lands_in_its_own_report_section():
    assert "visual" in CATEGORY_ORDER
    for cid in V.VISUAL_IDS:
        assert category_of(cid) == "visual"


# ------------------------------------------------------------------ overflow
def test_fixed_width_wider_than_the_screen_is_reported():
    found = V.overflow_findings(m(vw=390, els=[el(wpx=600)]))
    assert ids(found) == ["vis_fixed_width"]
    assert "600px" in found[0]["value"] and "390px" in found[0]["threshold"]


def test_a_box_inside_a_slider_or_a_transform_is_left_alone():
    in_slider = V.overflow_findings(m(vw=390, els=[el(r=(-50, 0, 100, 20), scroll_anc=True)]))
    assert in_slider == []
    animated = V.overflow_findings(m(vw=390, els=[el(r=(-50, 0, 100, 20), transformed=True)]))
    assert animated == []


def test_only_a_partly_visible_box_counts_as_cut():
    inside = V.overflow_findings(m(vw=390, els=[el(r=(-50, 0, 100, 20))]))
    assert ids(inside) == ["vis_overflow_left"]
    parked = V.overflow_findings(m(vw=390, els=[el(r=(-300, 0, 100, 20))]))
    assert parked == []


def test_right_edge_overflow_is_reported():
    found = V.overflow_findings(m(vw=390, els=[el(r=(350, 0, 200, 20))]))
    assert "vis_overflow_right" in ids(found)


def test_a_child_of_a_clipped_box_is_not_reported_twice():
    parent = el(sel="div.box", cw=120, sw=400, ox="hidden", kids=1)
    child = el(sel="div.box > div", r=(-20, 0, 400, 20), p=0, wpx=400)
    found = V.overflow_findings(m(vw=390, els=[parent, child]))
    assert ids(found) == ["vis_clipped_container"]


def test_a_slider_track_is_not_a_clipped_defect():
    track = el(cw=390, sw=2000, ox="hidden", kids=6)
    assert V.overflow_findings(m(vw=390, els=[track])) == []


def test_a_modest_clip_is_medium_and_a_wide_one_is_low():
    modest = V.overflow_findings(m(vw=390, els=[el(cw=374, sw=382, ox="hidden", kids=1)]))
    assert modest[0]["severity"] is None            # registry severity: medium
    wide = V.overflow_findings(m(vw=390, els=[el(cw=390, sw=1098, ox="hidden", kids=1)]))
    assert wide[0]["severity"] == "low"


def test_page_scroll_is_only_claimed_with_a_named_cause():
    assert V.overflow_findings(m(vw=390, scroll_width=800, els=[])) == []
    found = V.overflow_findings(m(vw=390, scroll_width=800, els=[el(wpx=600)]))
    assert "vis_page_hscroll" in ids(found)


# ------------------------------------------------------------------ contrast
def test_normal_text_needs_four_and_a_half():
    bad = V.contrast_findings(m(texts=[txt(color="#aaaaaa")]))
    assert ids(bad) == ["vis_contrast_text"]
    good = V.contrast_findings(m(texts=[txt(color="#767676")]))
    assert good == []


def test_large_text_needs_three():
    assert ids(V.contrast_findings(m(texts=[txt(color="#aaaaaa", fs=26)]))) == \
        ["vis_contrast_large"]
    # 3.4:1 passes for large text and still fails for body text
    assert V.contrast_findings(m(texts=[txt(color="#8a8a8a", fs=26)])) == []
    assert ids(V.contrast_findings(m(texts=[txt(color="#8a8a8a", fs=16)]))) == \
        ["vis_contrast_text"]


def test_text_over_a_photo_is_not_measured():
    assert V.contrast_findings(m(texts=[txt(color="#aaaaaa", measurable=False)])) == []


def test_placeholder_has_its_own_rule():
    found = V.contrast_findings(m(texts=[txt(color="#dddddd", placeholder=True)]))
    assert ids(found) == ["vis_contrast_placeholder"]


def test_a_link_needs_more_than_colour():
    fires = V.contrast_findings(m(texts=[txt(color="#111111", link=True,
                                             pcolor="#101010")]))
    assert ids(fires) == ["vis_contrast_link"]
    underlined = V.contrast_findings(m(texts=[txt(color="#111111", link=True,
                                                  pcolor="#101010",
                                                  deco="underline")]))
    assert underlined == []


def test_one_finding_per_colour_pair():
    found = V.contrast_findings(m(texts=[txt(sel="p.a", color="#aaaaaa"),
                                         txt(sel="p.b", color="#aaaaaa"),
                                         txt(sel="p.c", color="#aaaaaa")]))
    assert len(found) == 1 and found[0]["extra"]["elements"] == 3


# ---------------------------------------------------------------------- grid
def grid(kids, disp="grid"):
    return {"sel": "div.grid", "disp": disp, "kids": kids}


def kid(x, w, y=0):
    return {"x": x, "y": y, "w": w, "h": 40}


def test_uneven_columns_in_a_grid_are_reported():
    found = V.grid_findings(m(rows=[grid([kid(0, 100), kid(108, 140),
                                          kid(256, 100), kid(364, 100)])]))
    assert "vis_grid_uneven" in ids(found)


def test_a_flex_row_sizes_its_children_on_purpose():
    row = grid([kid(0, 60), kid(70, 120), kid(200, 80), kid(290, 60)], disp="flex")
    assert V.grid_findings(m(rows=[row])) == []


def test_an_uneven_gap_in_a_grid_is_reported():
    found = V.grid_findings(m(rows=[grid([kid(0, 60), kid(60, 60),
                                          kid(140, 60), kid(200, 60)])]))
    assert "vis_grid_gap" in ids(found)


def test_a_single_item_on_the_last_row_is_reported():
    found = V.grid_findings(m(rows=[grid([kid(0, 60), kid(60, 60), kid(120, 60),
                                          kid(180, 60), kid(0, 60, y=50)])]))
    assert "vis_grid_orphan" in ids(found)


def test_a_full_grid_is_silent():
    row = grid([kid(0, 60), kid(60, 60), kid(120, 60), kid(180, 60)])
    assert V.grid_findings(m(rows=[row])) == []


# ---------------------------------------------------------------------- clip
def clip(sw=200, cw=120, sh=20, ch=20, ox="hidden", oy="visible",
         ell=False, clamp=None, nowrap=False):
    return {"sw": sw, "cw": cw, "sh": sh, "ch": ch, "ox": ox, "oy": oy,
            "ell": ell, "clamp": clamp, "nowrap": nowrap}


def test_an_ellipsis_that_cuts_text_is_reported():
    found = V.clip_findings(m(texts=[txt(clip=clip(ell=True, nowrap=True))]))
    assert ids(found) == ["vis_clip_ellipsis"]


def test_a_vertical_cut_is_reported():
    found = V.clip_findings(m(texts=[txt(clip=clip(sh=57, ch=20, oy="hidden"))]))
    assert ids(found) == ["vis_clip_vertical"]


def test_a_line_clamp_that_really_cuts_is_reported():
    found = V.clip_findings(m(texts=[txt(clip=clip(sh=57, ch=38, clamp="2"))]))
    assert ids(found) == ["vis_clip_line_clamp"]


def test_text_that_fits_is_silent():
    assert V.clip_findings(m(texts=[txt(clip=clip(sw=100, cw=120))])) == []
    assert V.clip_findings(m(texts=[txt(chars=2, clip=clip(ell=True))])) == []


# --------------------------------------------------------------------- brand
def test_a_site_without_a_palette_says_nothing():
    assert V.brand_findings(m(color_use={"#c81e5b": 30})) == []


def test_a_neutral_grey_is_never_a_brand_colour():
    pal = {"theme": "#0f766e", "vars": []}
    assert V.brand_findings(m(palette=pal, color_use={"#1f2937": 40})) == []


def test_a_tint_of_the_brand_hue_is_its_own_colour():
    pal = {"theme": "#0f3b2c", "vars": []}
    assert V.brand_findings(m(palette=pal, color_use={"#21795a": 20})) == []


def test_a_foreign_hue_used_repeatedly_is_reported():
    pal = {"theme": "#0f3b2c", "vars": []}
    found = V.brand_findings(m(palette=pal, color_use={"#a32b21": 33}))
    assert ids(found) == ["vis_brand_off_color"]
    assert "#a32b21" in found[0]["value"] and "33" in found[0]["value"]


def test_too_many_hue_families_is_reported():
    pal = {"theme": "#0f766e", "vars": []}
    use = {"#c81e5b": 6, "#2563eb": 6, "#f59e0b": 6, "#16a34a": 6}
    found = V.brand_findings(m(palette=pal, color_use=use))
    assert "vis_brand_many_accents" in ids(found)


def test_one_brand_family_is_not_too_many():
    pal = {"theme": "#0f766e", "vars": []}
    use = {"#0f766e": 50, "#14503c": 20, "#21795a": 10}
    assert V.brand_findings(m(palette=pal, color_use=use)) == []


# -------------------------------------------------------------------- runner
def test_viewports_parse_and_fall_back():
    assert R.viewports("") == list(R.DEFAULT_VIEWPORTS)
    assert R.viewports("800x600, 320x568") == [(800, 600), (320, 568)]
    assert R.viewports("nonsense") == list(R.DEFAULT_VIEWPORTS)


class _Page:
    def __init__(self, pid, url):
        self.id, self.url = pid, url


def test_the_home_page_is_rendered_first():
    pages = [_Page(1, "https://x.test/blog/post-1"), _Page(2, "https://x.test/"),
             _Page(3, "https://x.test/pricing")]
    picked = R._pages_to_render(pages, 2)
    assert [p.id for p in picked] == [2, 1]


def test_no_playwright_means_the_phase_never_measured_anything(monkeypatch):
    # None, not []: the audit marks the visual checks skipped instead of
    # reporting a clean page no browser ever looked at (item 76).
    monkeypatch.setitem(sys.modules, "playwright", None)
    monkeypatch.setitem(sys.modules, "playwright.sync_api", None)
    assert R.run_visual_audit([_Page(1, "https://x.test/")], settings=None) is None


def test_one_defect_seen_at_two_widths_is_one_finding():
    seen, order = {}, []
    measured = m(vw=390, els=[el(sel="div.wide", wpx=600)])
    R._collect(measured, _Page(7, "https://x.test/"), 390, 844, 5, seen, order)
    R._collect(measured, _Page(7, "https://x.test/"), 320, 568, 5, seen, order)
    issues = R._as_issues(seen, order)
    assert len(issues) == 1
    assert issues[0]["details"]["viewports"] == ["390x844", "320x568"]
    assert issues[0]["page_id"] == 7
    for key in ("selector", "value", "threshold", "url"):
        assert issues[0]["details"][key]


def test_a_page_cannot_flood_one_check():
    seen, order = {}, []
    els = [el(sel=f"div.w{i}", wpx=900) for i in range(12)]
    R._collect(m(vw=390, els=els), _Page(1, "https://x.test/"), 390, 844, 3,
               seen, order)
    assert len(R._as_issues(seen, order)) == 3


# ---------------------------------------------------- the real browser, once
def test_the_measurement_script_runs_in_a_real_browser():
    pytest.importorskip("playwright.sync_api")
    from playwright.sync_api import sync_playwright

    from app.core.visual.measure import MEASURE_JS

    clean = """<html><head><meta name="viewport" content="width=device-width,initial-scale=1">
      <meta name="theme-color" content="#0f766e"><style>
      body{margin:0;background:#fff;color:#1f2937;font-family:sans-serif}
      .c{display:grid;grid-template-columns:repeat(4,1fr);gap:16px;padding:16px}
      .c>div{background:#f8fafc;min-width:0;padding:8px}</style></head>
      <body><p>نص واضح بتباين كافي للقراءة</p>
      <div class="c"><div>1</div><div>2</div><div>3</div><div>4</div></div></body></html>"""

    broken = """<html><head><meta name="viewport" content="width=device-width,initial-scale=1">
      <style>body{margin:0;background:#fff}
      .wide{width:600px;background:#eef}
      .faint{color:#aaa}
      .cut{width:120px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}</style>
      </head><body><p class="faint">نص باهت جدا على خلفية بيضاء</p>
      <div class="wide">صندوق عريض</div>
      <div class="cut">نص طويل سيتم قصه بثلاث نقط هنا</div></body></html>"""

    with sync_playwright() as pw:
        browser = pw.chromium.launch(args=["--no-sandbox", "--disable-dev-shm-usage"])
        try:
            for width, height in ((390, 844), (320, 568)):
                page = browser.new_page(viewport={"width": width, "height": height})
                page.set_content(clean, wait_until="load")
                clean_found = V.findings(page.evaluate(MEASURE_JS))
                assert clean_found == [], (width, ids(clean_found))

                page.set_content(broken, wait_until="load")
                broken_ids = set(ids(V.findings(page.evaluate(MEASURE_JS))))
                assert {"vis_contrast_text", "vis_fixed_width", "vis_clip_ellipsis"} \
                    <= broken_ids, broken_ids
                page.close()
        finally:
            browser.close()


# --- Item 76: a phase cut short keeps the results it already had -----------
# On run 41 the text budget ran out, the browser phase was abandoned at the
# hard wall, and all 17 visual checks were marked skipped although pages had
# already been measured (6 skipped vs 23 — Fathi, 2026-12-05).

def test_findings_survive_the_deadline_when_a_page_was_measured():
    from app.core.audit.runner import _visual_findings
    snap = {"pages": 1, "issues": [{"check_id": "vis_page_hscroll"}]}
    assert _visual_findings(None, snap) == ([{"check_id": "vis_page_hscroll"}], True)


def test_no_measured_page_means_skipped_not_clean():
    from app.core.audit.runner import _visual_findings
    assert _visual_findings(None, {"pages": 0, "issues": []}) == ([], False)
    assert _visual_findings(None, None) == ([], False)


def test_a_completed_phase_wins_over_the_snapshot():
    from app.core.audit.runner import _visual_findings
    snap = {"pages": 1, "issues": [{"check_id": "old"}]}
    assert _visual_findings([{"check_id": "new"}], snap) == ([{"check_id": "new"}], True)


def test_the_render_loop_hands_over_each_measured_page(monkeypatch):
    import time as _t
    snap = {"pages": 0, "issues": []}

    class _Slot:
        def acquire(self, blocking=False):
            return True

        def release(self):
            pass

    def fake_render(pages, targets, sizes, timeout_ms, budget_s, per_check,
                    started, seen, order, snapshot=None, guard_mb=None):
        snapshot["pages"] += 1
        snapshot["issues"] = [{"check_id": "vis_page_hscroll"}]
        _t.sleep(0.4)
        return []

    monkeypatch.setattr(R, "_BROWSER_SLOT", _Slot())
    monkeypatch.setattr(R, "_render", fake_render)
    # The guard is not what this test is about, and by the time the full suite
    # reaches it the test process itself is over 300MB, so pin the number.
    monkeypatch.setattr("app.core.memlog.current_mb", lambda: 120.0)
    out = R.run_visual_audit([_Page(1, "https://x.test/")], settings=None,
                             max_seconds=0.1, snapshot=snap)
    assert out == [] and snap["pages"] == 1

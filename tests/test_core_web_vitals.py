"""Core Web Vitals checks: the thresholds, the payload shape, the honest gap.

Knowledge base R27/R28: LCP 2.5s, INP 200ms, CLS 0.1 (web.dev/vitals).
No network, no database: a fake Ctx carries the stored PageSpeed payload.
"""
from __future__ import annotations

import os
import sys
from types import SimpleNamespace as NS

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.core.audit.base import Ctx  # noqa: E402
from app.core.audit import checks  # noqa: E402,F401  (registers the ids)
from app.core.audit.base import REGISTRY  # noqa: E402
from app.core.audit.checks import core_web_vitals as cwv  # noqa: E402


def ctx(pagespeed=None):
    return Ctx(pages=[], all_pages=[], base_url="https://example.com",
               settings=None, pagespeed=pagespeed)


def run(check_id, ctx_):
    return REGISTRY[check_id].issues(ctx_)


def test_thresholds_are_the_published_ones():
    assert cwv.LCP_MAX_MS == 2500
    assert cwv.INP_MAX_MS == 200
    assert cwv.CLS_MAX == 0.1


def test_good_metrics_raise_nothing():
    ps = {"url": "https://example.com", "lab": {"lcp_ms": 1800, "cls": 0.02},
          "field": {"inp_ms": 120}}
    assert cwv.verdicts(ps) == []
    for cid in ("cwv_lcp_slow", "cwv_cls_high", "cwv_inp_slow"):
        assert run(cid, ctx(ps)) == []


def test_each_metric_past_its_limit_is_reported():
    ps = {"url": "https://example.com", "lab": {"lcp_ms": 4100, "cls": 0.31},
          "field": {"inp_ms": 350}}
    verdicts = {v[0]: v for v in cwv.verdicts(ps)}
    assert set(verdicts) == {"lcp", "cls", "inp"}
    assert verdicts["lcp"][1] == 4100 and verdicts["lcp"][2] == 2500
    assert verdicts["cls"][2] == 0.1
    assert verdicts["inp"][1] == 350

    lcp = run("cwv_lcp_slow", ctx(ps))
    assert len(lcp) == 1
    assert lcp[0]["severity"] == "medium"
    assert lcp[0]["details"]["value"] == 4100
    assert lcp[0]["details"]["limit"] == 2500
    assert len(run("cwv_cls_high", ctx(ps))) == 1
    assert len(run("cwv_inp_slow", ctx(ps))) == 1


def test_field_values_win_and_lab_is_the_fallback():
    both = {"lab": {"lcp_ms": 3000}, "field": {"lcp_ms": 1000}}
    assert cwv.verdicts(both) == []          # real users are fine
    field_only = {"lab": {"lcp_ms": None}, "field": {"lcp_ms": 3000}}
    assert cwv.verdicts(field_only)[0][3] == "field"
    lab_only = {"lab": {"lcp_ms": 3000}, "field": {}}
    assert cwv.verdicts(lab_only)[0][3] == "lab"


def test_no_pagespeed_result_is_said_out_loud():
    assert run("cwv_not_measured", ctx(None))[0]["severity"] == "info"
    # and it is not reported when a measurement exists
    assert run("cwv_not_measured", ctx({"lab": {"lcp_ms": 1000}})) == []


def test_payload_from_row_normalises_crux_cls():
    row = NS(url="https://example.com", strategy="mobile", finished_at=None,
             metrics={"lcp": {"display": "1.2 s", "value": 1200},
                      "cls": {"display": "0.01", "value": 0.01}},
             field_data={"metrics": {
                 "CUMULATIVE_LAYOUT_SHIFT_SCORE": {"percentile": 25},
                 "INTERACTION_TO_NEXT_PAINT": {"percentile": 180},
                 "LARGEST_CONTENTFUL_PAINT_MS": {"percentile": 2400}}})
    ps = cwv.payload_from_row(row)
    assert ps["lab"]["lcp_ms"] == 1200
    assert ps["field"]["cls"] == 0.25      # CrUX reports 25, the scale is 0-1
    assert ps["field"]["inp_ms"] == 180
    assert ps["field"]["lcp_ms"] == 2400
    # a real-user CLS of 0.25 is past the 0.1 limit even though lab CLS passed
    assert [v[0] for v in cwv.verdicts(ps)] == ["cls"]


def test_payload_from_row_survives_empty_json():
    row = NS(url="https://example.com", strategy="mobile", finished_at=None,
             metrics=None, field_data=None)
    ps = cwv.payload_from_row(row)
    assert ps["lab"] == {"lcp_ms": None, "cls": None, "tbt_ms": None}
    assert cwv.verdicts(ps) == []


def test_cwv_issues_land_in_the_performance_section():
    from app.core.reports.categories import category_of
    assert category_of("cwv_lcp_slow") == "performance"
    assert category_of("cwv_cls_high") == "performance"
    assert category_of("cwv_inp_slow") == "performance"
    assert category_of("cwv_not_measured") == "technical"

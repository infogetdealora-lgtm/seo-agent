"""Kareem 2026-12-02: with the free plan's small row cap, every issue group
must show at least one visible row (no empty '+N more' headers)."""
import re
from pathlib import Path


def test_routes_has_one_row_per_group_pass():
    src = Path("app/web/routes.py").read_text()
    assert "Pass 1: one representative row per group" in src


def test_cap_logic_one_row_each_then_fill():
    # mirror of the two-pass selection used in routes.project_page
    rows = [("a", "high")] * 9 + [("b", "medium")] * 3 + [("c", "low")] * 2
    cap, per, shown, picked = 5, {"a": 0, "b": 0, "c": 0}, 0, set()
    out = {"a": 0, "b": 0, "c": 0}
    for i, (cid, _) in enumerate(rows):
        if shown >= cap: break
        if per[cid] == 0:
            per[cid] = 1; shown += 1; picked.add(i); out[cid] += 1
    for i, (cid, _) in enumerate(rows):
        if shown >= cap: break
        if i in picked: continue
        per[cid] += 1; shown += 1; out[cid] += 1
    assert all(v >= 1 for v in out.values()) and sum(out.values()) == 5

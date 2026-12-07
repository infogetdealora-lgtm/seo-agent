"""R139: one GEO score, over the pillars that were actually measured."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.core.geo.score import PILLARS, UNMEASURED, score  # noqa: E402

ALL = {cid for _, _, _, checks in PILLARS for cid, _ in checks}


def test_a_clean_audit_scores_100_over_the_pillars_it_ran():
    got = score(run_checks=ALL, failed_checks=set())
    assert got["score"] == 100.0
    assert got["band"] == "قوي"
    assert got["coverage"] == 1.0


def test_a_failure_lowers_the_pillar_and_the_total():
    got = score(run_checks=ALL, failed_checks={"cit_no_direct_answer"})
    pillar = next(p for p in got["pillars"] if p["id"] == "answer_first")
    assert pillar["score"] == 92
    assert pillar["failed"] == ["cit_no_direct_answer"]
    assert got["score"] < 100


def test_a_pillar_that_never_ran_is_not_measured_and_not_zero():
    ran = ALL - {"vis_focus_missing", "vis_link_purpose", "vis_touch_small"}
    got = score(run_checks=ran, failed_checks=set())
    acc = next(p for p in got["pillars"] if p["id"] == "accessibility")
    assert acc["measured"] is False
    assert acc["score"] is None
    # a clean measured set still scores 100: the missing pillar is excluded,
    # not counted as a failure
    assert got["score"] == 100.0
    assert got["coverage"] < 1.0


def test_nothing_measured_is_no_score_not_zero():
    got = score(run_checks=set(), failed_checks={"title_missing"})
    assert got["score"] is None
    assert got["band"] is None
    assert got["coverage"] == 0.0


def test_a_check_outside_every_pillar_does_not_move_the_score():
    got = score(run_checks=ALL, failed_checks={"title_missing"})
    assert got["score"] == 100.0


def test_every_pillar_check_appears_once():
    seen = []
    for _, _, _, checks in PILLARS:
        seen += [cid for cid, _ in checks]
    assert len(seen) == len(set(seen))


def test_unmeasured_pillars_are_named_so_the_score_does_not_overclaim():
    got = score(run_checks=ALL, failed_checks=set())
    assert got["unmeasured_pillars"] == UNMEASURED
    assert len(got["unmeasured_pillars"]) >= 5
    assert "غير مقاسة" in got["note_ar"]

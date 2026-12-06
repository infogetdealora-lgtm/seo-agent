"""Item 84: every number in the app has a named source and a test behind it.

Fathi would not close the item on a claim, so the review is a measurement:
scripts/kb/audit_rules.py counts the 296 rules against their sources and the
check registry, and these tests stop the count from sliding backwards.
"""
import importlib.util
import pathlib

ROOT = pathlib.Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location("audit_rules", ROOT / "scripts/kb/audit_rules.py")
A = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(A)


def test_every_rule_names_its_source_and_quotes_it():
    for r in A.rules():
        assert r.get("source_name") and r.get("source_url"), r["id"]
        assert (r.get("quote") or "").strip(), r["id"]


def test_no_rule_points_at_a_check_that_does_not_exist():
    """A rule naming a check the code no longer has is a silent hole."""
    assert A.measure()["stale_checks"] == []


def test_every_excused_id_is_real_and_really_not_a_check():
    known = A.registry_ids()
    corpus = {c for r in A.rules() for c in (r.get("app_checks") or [])}
    for cid, why in A.NOT_A_CHECK.items():
        assert why.strip(), cid
        assert cid in corpus, f"{cid} is excused but no rule points at it any more"
        assert cid not in known, f"{cid} is a real check now - drop the excuse"


def test_the_rules_without_a_check_are_counted_not_ignored():
    m = A.measure()
    assert m["with_check"] + m["without_check"] == m["total"]
    assert m["without_check"] > 0, "a rule with no check is declared unmeasured, not deleted"


def test_the_number_of_checks_a_test_names_never_drops():
    """98 of 98 today: 81 before the eleven that had none were given tests, plus
    the five technical checks in item 3 and the accessibility bypass-blocks
    check. This is a ratchet: a new check
    id with no test behind it fails here, and the number never slides back."""
    m = A.measure()
    assert m["checks_named_in_tests"] >= 99, m
    assert m["mapped_checks"] == 99, m


def test_the_written_review_matches_the_live_numbers():
    m = A.measure()
    doc = (ROOT / "docs/knowledge-base/rules-audit.md").read_text(encoding="utf-8")
    assert f"{m['sourced']} من {m['total']}" in doc
    assert f"{m['with_check']}" in doc and f"{m['without_check']}" in doc

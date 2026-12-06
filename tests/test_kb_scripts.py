# -*- coding: utf-8 -*-
"""Tests for the knowledge-base build scripts (merge, quote verification, doc)."""
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts" / "kb"))

import gen_doc  # noqa: E402
import merge_batch  # noqa: E402
import verify_quotes  # noqa: E402


def _batch():
    return {
        "batch": 2,
        "sources": [{"key": "demo", "name": "Demo Page", "url": "https://example.com/demo",
                     "version": "v1", "type": "official"}],
        "rules": [{"id": "R99", "layer": "technical", "rule_ar": "قاعدة تجريبية",
                   "source_key": "demo", "quote": "the exact sentence", "confidence": "official",
                   "app_checks": [], "status": "ناقصة"}],
    }


def test_merge_is_idempotent_and_enriches(tmp_path):
    corpus = tmp_path / "rules.json"
    corpus.write_text(json.dumps({"sources": [], "rules": []}, ensure_ascii=False), encoding="utf-8")
    batch_path = tmp_path / "batch.json"
    batch_path.write_text(json.dumps(_batch(), ensure_ascii=False), encoding="utf-8")

    first = merge_batch.merge(batch_path, corpus)
    second = merge_batch.merge(batch_path, corpus)
    data = json.loads(corpus.read_text(encoding="utf-8"))

    assert first["rules_added"] == 1 and first["sources_added"] == 1
    assert second["rules_added"] == 0 and second["sources_added"] == 0
    assert len(data["rules"]) == 1 and len(data["sources"]) == 1

    rule = data["rules"][0]
    assert rule["source_name"] == "Demo Page"
    assert rule["source_url"] == "https://example.com/demo"
    assert rule["source_version"] == "v1"
    assert rule["layer_ar"] and rule["confidence_ar"]
    assert data["stats"]["rules"] == 1


def test_merge_defaults_old_rules_to_batch_one(tmp_path):
    corpus = tmp_path / "rules.json"
    corpus.write_text(json.dumps({
        "sources": [{"key": "demo", "name": "Demo Page", "url": "https://example.com/demo",
                     "version": "v1", "type": "official"}],
        "rules": [{"id": "R01", "layer": "technical", "source_key": "demo",
                   "quote": "x", "confidence": "official", "status": "مغطاة"}],
    }, ensure_ascii=False), encoding="utf-8")
    batch_path = tmp_path / "batch.json"
    batch_path.write_text(json.dumps(_batch(), ensure_ascii=False), encoding="utf-8")

    merge_batch.merge(batch_path, corpus)
    data = json.loads(corpus.read_text(encoding="utf-8"))
    assert data["rules"][0]["batch"] == 1
    assert data["stats"]["batches"] == [1, 2]


def test_update_refreshes_an_existing_rule_in_place(tmp_path):
    corpus = tmp_path / "rules.json"
    corpus.write_text(json.dumps({
        "sources": [{"key": "demo", "name": "Demo Page", "url": "https://example.com/demo",
                     "version": "v1", "type": "official"}],
        "rules": [{"id": "R99", "layer": "technical", "source_key": "demo",
                   "quote": "the exact sentence", "confidence": "official",
                   "app_checks": [], "status": "ناقصة"}],
    }, ensure_ascii=False), encoding="utf-8")
    batch = _batch()
    batch["rules"][0]["app_checks"] = ["trust_entity_missing"]
    batch["rules"][0]["status"] = "جزئية"
    batch_path = tmp_path / "batch.json"
    batch_path.write_text(json.dumps(batch, ensure_ascii=False), encoding="utf-8")

    result = merge_batch.merge(batch_path, corpus, update=True)
    data = json.loads(corpus.read_text(encoding="utf-8"))
    assert result["rules_updated"] == 1 and result["rules_added"] == 0
    assert len(data["rules"]) == 1
    assert data["rules"][0]["app_checks"] == ["trust_entity_missing"]
    assert data["rules"][0]["status"] == "جزئية"


def test_verify_quotes_accepts_exact_quote_and_rejects_tampered_one(tmp_path):
    page = tmp_path / "page.md"
    page.write_text("Intro.\n\nThe exact\n sentence is here.\n", encoding="utf-8")
    corpus = tmp_path / "rules.json"
    corpus.write_text(json.dumps({"rules": [
        {"id": "R01", "source_key": "demo", "quote": "The exact sentence is here."},
    ]}, ensure_ascii=False), encoding="utf-8")

    ok = verify_quotes.verify(corpus, {"demo": str(page)}, quiet=True)
    assert ok["matched"] == 1 and ok["failed"] == 0 and ok["rate"] == 100.0

    corpus.write_text(json.dumps({"rules": [
        {"id": "R01", "source_key": "demo", "quote": "The exact sentence is not here."},
    ]}, ensure_ascii=False), encoding="utf-8")
    bad = verify_quotes.verify(corpus, {"demo": str(page)}, quiet=True)
    assert bad["matched"] == 0 and bad["failed"] == 1
    assert bad["failures"][0][0] == "R01"


def test_verify_quotes_tolerates_the_pdf_hyphen_space(tmp_path):
    # Saved PDF text reads "16- pillar"; the quote a human writes is "16-pillar".
    page = tmp_path / "page.md"
    page.write_text("We introduce GEO- 16, a 16- pillar auditing framework.", encoding="utf-8")
    corpus = tmp_path / "rules.json"
    corpus.write_text(json.dumps({"rules": [
        {"id": "R01", "source_key": "demo",
         "quote": "We introduce GEO-16, a 16-pillar auditing framework."},
    ]}, ensure_ascii=False), encoding="utf-8")
    result = verify_quotes.verify(corpus, {"demo": str(page)}, quiet=True)
    assert result["matched"] == 1 and result["failed"] == 0


def test_verify_quotes_reports_unmapped_source(tmp_path):
    corpus = tmp_path / "rules.json"
    corpus.write_text(json.dumps({"rules": [
        {"id": "R01", "source_key": "missing", "quote": "anything"},
    ]}, ensure_ascii=False), encoding="utf-8")
    result = verify_quotes.verify(corpus, {}, quiet=True)
    assert result["skipped"] == 1 and result["failed"] == 0
    assert "no source text mapped" in result["failures"][0][2]


def test_gen_doc_renders_rules_and_quotes(tmp_path):
    corpus = tmp_path / "rules.json"
    corpus.write_text(json.dumps({
        "sources": [{"key": "demo", "name": "Demo Page", "url": "https://example.com/demo",
                     "version": "v1", "confidence_ar": "مؤكد من توثيق رسمي"}],
        "rules": [{"id": "R99", "batch": 2, "layer": "technical", "layer_ar": "تقني/زحف",
                   "rule_ar": "قاعدة تجريبية", "source_key": "demo", "source_name": "Demo Page",
                   "source_url": "https://example.com/demo", "source_version": "v1",
                   "quote": "the exact sentence", "confidence": "official",
                   "confidence_ar": "مؤكد من توثيق رسمي", "app_checks": ["fetch_error"],
                   "status": "ناقصة", "note_ar": ""}],
    }, ensure_ascii=False), encoding="utf-8")
    out = tmp_path / "kb.md"
    subprocess.run([sys.executable, str(ROOT / "scripts" / "kb" / "gen_doc.py"),
                    "--corpus", str(corpus), "--out", str(out)],
                   check=True, capture_output=True)
    text = out.read_text(encoding="utf-8")
    assert "R99" in text
    assert "the exact sentence" in text
    assert "https://example.com/demo" in text
    assert "الدفعة 2" in text


def test_committed_corpus_is_well_formed():
    data = json.loads((ROOT / "docs" / "knowledge-base" / "rules.json").read_text(encoding="utf-8"))
    keys = {s["key"] for s in data["sources"]}
    ids = [r["id"] for r in data["rules"]]
    assert len(ids) == len(set(ids)), "rule ids must be unique"
    assert len(data["rules"]) >= 296
    assert data["stats"]["rules"] == len(data["rules"])
    for rule in data["rules"]:
        assert rule["quote"].strip(), f"{rule['id']} has no quote"
        assert rule["source_key"] in keys, f"{rule['id']} points at an unknown source"
        assert rule["source_url"].startswith("http"), f"{rule['id']} has no source URL"
        assert rule["confidence"] in {"official", "peer_reviewed", "patent", "proposal", "inference"}
        assert rule["status"] in {"مغطاة", "جزئية", "ناقصة", "توجيه"}
        assert rule["batch"] in {1, 2, 3, 4, 5, 6}

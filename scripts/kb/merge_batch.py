"""Merge one authored batch into the knowledge base.

    python3 scripts/kb/merge_batch.py docs/knowledge-base/batches/batch-02.json [--update]

A batch carries its own sources and rules. Merging is additive and idempotent:
a source key or rule id that is already in rules.json is left as it is, so the
same batch can be re-run after a fix without duplicating anything. Every rule
is then enriched from its source record (source name, URL, version, Arabic
layer and confidence labels) so the corpus stays uniform across batches, and
the stats block is recomputed from the rules that are actually there.
"""

CONF_AR = {
    "official": "مؤكد من توثيق رسمي",
    "peer_reviewed": "بحث محكّم",
    "patent": "براءة مسجّلة",
    "proposal": "مقترح غير معياري",
    "inference": "استنتاج",
}

LAYER_AR = {
    "technical": "تقني/زحف", "content": "محتوى", "links": "روابط ومسارات",
    "structured": "بيانات منظمة", "trust": "ثقة وكيان (E-E-A-T)",
    "performance": "أداء", "accessibility": "وصولية",
    "aeo": "AEO / محركات الإجابة", "geo": "GEO / محركات توليدية",
}


def enrich(rule: dict, sources: dict) -> dict:
    """Fill the source-derived fields from the rule's source record."""
    rule.setdefault("batch", 1)
    rule.setdefault("app_checks", [])
    rule.setdefault("note_ar", "")
    rule["layer_ar"] = LAYER_AR.get(rule.get("layer", ""), rule.get("layer", ""))
    rule["confidence_ar"] = CONF_AR.get(rule.get("confidence", ""), rule.get("confidence", ""))
    src = sources.get(rule.get("source_key"))
    if src:
        rule["source_name"] = src.get("name", rule.get("source_name", ""))
        rule["source_url"] = src.get("url", rule.get("source_url", ""))
        rule["source_version"] = src.get("version", rule.get("source_version", ""))
    return rule


import json
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CORPUS = ROOT / "docs" / "knowledge-base" / "rules.json"


def merge(batch_path: Path, corpus_path: Path = CORPUS, update: bool = False) -> dict:
    batch = json.loads(batch_path.read_text(encoding="utf-8"))
    data = json.loads(corpus_path.read_text(encoding="utf-8"))

    have_src = {s["key"] for s in data.get("sources", [])}
    added_src = 0
    for src in batch.get("sources", []):
        if src["key"] in have_src:
            continue
        data.setdefault("sources", []).append(src)
        have_src.add(src["key"])
        added_src += 1

    by_id = {r["id"]: r for r in data.get("rules", [])}
    added = updated = 0
    for rule in batch.get("rules", []):
        if rule["id"] in by_id:
            # A later batch may correct an earlier rule (a check that now
            # exists, a status that changed). Without --update the corpus is
            # append-only and the old wording stands.
            if update:
                merged = dict(by_id[rule["id"]])
                merged.update(rule)
                by_id[rule["id"]].update(merged)
                updated += 1
            continue
        rule.setdefault("batch", batch.get("batch", 1))
        data.setdefault("rules", []).append(rule)
        by_id[rule["id"]] = rule
        added += 1

    by_key = {s["key"]: s for s in data["sources"]}
    data["rules"] = [enrich(r, by_key) for r in data["rules"]]

    status = Counter(r.get("status", "") for r in data["rules"])
    conf = Counter(r.get("confidence", "") for r in data["rules"])
    data["stats"] = {
        "rules": len(data["rules"]),
        "sources_total": len(data["sources"]),
        "sources_used": len({r["source_key"] for r in data["rules"]}),
        "by_status": dict(status),
        "by_confidence": dict(conf),
        "batches": sorted({r.get("batch", 1) for r in data["rules"]}),
    }
    corpus_path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n",
                           encoding="utf-8")
    return {"rules_added": added, "rules_updated": updated, "sources_added": added_src,
            "rules_total": len(data["rules"]),
            "sources_total": len(data["sources"]), "by_status": dict(status)}


if __name__ == "__main__":
    if len(sys.argv) < 2:
        raise SystemExit(__doc__)
    print(merge(Path(sys.argv[1]), update="--update" in sys.argv))

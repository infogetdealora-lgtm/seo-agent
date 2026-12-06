"""The knowledge-base store: load once, answer from memory.

The corpus is `docs/knowledge-base/rules.json` (a path a test can override
with ZUHOOR_KB_PATH). It is read on first use and never re-read: the file
ships with the code, so a deploy is the only thing that changes it. Nothing
here touches the database, the network, or a model.
"""
from __future__ import annotations

import json
import os
import threading
from pathlib import Path

from .bm25 import BM25
from .tokenize import expand, tokenize

_DEFAULT = Path(__file__).resolve().parents[3] / "docs" / "knowledge-base" / "rules.json"

_lock = threading.Lock()
_cache: dict | None = None

_FIELDS = ("id", "layer", "layer_ar", "rule_ar", "source_name", "source_url",
           "source_version", "quote", "confidence", "confidence_ar",
           "app_checks", "status", "note_ar")


def corpus_path() -> Path:
    return Path(os.environ.get("ZUHOOR_KB_PATH") or _DEFAULT)


def _doc_text(rule: dict) -> str:
    """What one rule is indexed by.

    The Arabic rule is doubled because it is what a person's question matches;
    the quote, the source name, the check ids and the note are what an
    engineer's question matches ("cwv_lcp_slow", "robots.txt", "E-E-A-T").
    """
    rule_ar = rule.get("rule_ar") or ""
    return " ".join([
        rule_ar, rule_ar,
        rule.get("layer_ar") or "",
        rule.get("quote") or "",
        rule.get("source_name") or "",
        " ".join(rule.get("app_checks") or []),
        rule.get("note_ar") or "",
    ])


def _build() -> dict:
    path = corpus_path()
    data = json.loads(path.read_text(encoding="utf-8"))
    rules = data.get("rules") if isinstance(data, dict) else data
    rules = [r for r in (rules or []) if r.get("id") and r.get("rule_ar")]
    docs = [tokenize(_doc_text(r)) for r in rules]
    return {
        "path": str(path),
        "bm25": BM25(docs),
        "rules": rules,
        "meta": [{k: r.get(k) for k in _FIELDS} for r in rules],
        "sources": (data.get("sources") or []) if isinstance(data, dict) else [],
    }


def index() -> dict:
    """The built index, built once per process."""
    global _cache
    if _cache is None:
        with _lock:
            if _cache is None:
                _cache = _build()
    return _cache


def reset() -> None:
    """Drop the cache (tests change ZUHOOR_KB_PATH between cases)."""
    global _cache
    with _lock:
        _cache = None


def stats() -> dict:
    idx = index()
    statuses: dict[str, int] = {}
    for rule in idx["rules"]:
        key = rule.get("status") or ""
        statuses[key] = statuses.get(key, 0) + 1
    return {"rules": len(idx["rules"]), "sources": len(idx["sources"]),
            "by_status": statuses, "path": idx["path"]}


def ask(query: str, k: int = 8, layer: str | None = None,
        min_score: float = 0.0, failed_checks: set[str] | None = None) -> list[dict]:
    """The rules most relevant to `query`, best first.

    Returns [] for an empty or all-stopword query: "no match" is an answer,
    and a random rule served as a match is worse than none.

    `failed_checks` is the gate that keeps the knowledge base honest (rule from
    the trust layer, 2026-12-06): pass the check ids that actually failed in
    this audit and only rules measured by one of them come back. A rule with no
    check attached never passes the gate, because a recommendation nobody
    measured is an opinion, not a finding. Omit the argument for a plain
    question ("what does the source say about X?"), which is not a
    recommendation and is not gated.
    """
    tokens = expand(tokenize(query))
    if not tokens:
        return []
    idx = index()
    scores = idx["bm25"].scores(tokens)
    order = sorted(range(len(scores)), key=lambda i: -scores[i])
    out = []
    for i in order:
        if scores[i] <= min_score:
            break
        meta = idx["meta"][i]
        if layer and meta.get("layer") != layer:
            continue
        if failed_checks is not None and not (set(meta.get("app_checks") or [])
                                              & set(failed_checks)):
            continue
        hit = dict(meta)
        hit["score"] = round(scores[i], 3)
        out.append(hit)
        if len(out) >= max(1, k):
            break
    return out


def rules_for_failures(failed_check_ids) -> list[dict]:
    """The rules whose own check failed in this audit, in corpus order.

    This is the only way the knowledge base may feed a recommendation: the
    audit found a problem, and these are the sourced rules that measure it.
    """
    wanted = set(failed_check_ids or [])
    if not wanted:
        return []
    out = []
    for meta in index()["meta"]:
        if set(meta.get("app_checks") or []) & wanted:
            hit = dict(meta)
            hit["matched_checks"] = sorted(set(meta.get("app_checks") or []) & wanted)
            out.append(hit)
    return out


def rule(rule_id: str) -> dict | None:
    for meta in index()["meta"]:
        if meta.get("id") == rule_id:
            return dict(meta)
    return None

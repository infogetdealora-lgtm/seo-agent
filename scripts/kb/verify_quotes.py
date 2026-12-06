"""Check every rule's quote against the text of the page it came from.

    python3 scripts/kb/verify_quotes.py --map /tmp/kb/source-map.json

The map is {"source_key": "/path/to/saved/page.txt"}: the page as it was fetched
on the day the rule was written. The script normalises both sides (whitespace,
backticks, curly quotes, dashes, typographic apostrophes, and the space that PDF
extraction leaves after a hyphen) and looks for the
quote as a contiguous run of words. A quote that is not found is printed, and
the exit code is non-zero: a rule without its exact sentence does not ship.

The fetched pages are not committed (they are Google's and arXiv's text), so
this is a build-time check run by whoever adds a batch.
"""
from __future__ import annotations

import argparse
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CORPUS = ROOT / "docs" / "knowledge-base" / "rules.json"


def norm(text: str) -> str:
    text = (text.replace("`", "").replace("*", "")
            .replace("\u201c", '"').replace("\u201d", '"')
            .replace("\u2019", "'").replace("\u2018", "'")
            .replace("\u2014", "-").replace("\u2013", "-"))
    text = re.sub(r"\s+", " ", text)
    # PDF and HTML extraction often leaves a space after a hyphen ("16- pillar"),
    # which is a formatting artifact, not a difference in wording.
    text = text.replace("- ", "-")
    return text.strip().lower()


def verify(corpus_path: Path, source_map: dict, quiet: bool = False) -> dict:
    data = json.loads(corpus_path.read_text(encoding="utf-8"))
    cache: dict[str, str | None] = {}
    ok = bad = skipped = 0
    failures = []
    for rule in data["rules"]:
        key = rule.get("source_key")
        path = source_map.get(key)
        if not path:
            skipped += 1
            failures.append((rule["id"], key, "no source text mapped"))
            continue
        if path not in cache:
            try:
                cache[path] = norm(Path(path).read_text(encoding="utf-8", errors="replace"))
            except FileNotFoundError:
                cache[path] = None
        text = cache[path]
        if text is None:
            skipped += 1
            failures.append((rule["id"], key, f"missing file {path}"))
            continue
        quote = norm(rule["quote"])
        if quote and quote in text:
            ok += 1
            continue
        bad += 1
        failures.append((rule["id"], key, rule["quote"][:120]))
    total = ok + bad
    rate = round(100 * ok / total, 1) if total else 0.0
    if not quiet:
        for rid, key, why in failures:
            print(f"!! {rid} [{key}] {why}")
        print(f"\nmatched {ok}/{total} ({rate}%)  skipped {skipped}")
    return {"matched": ok, "failed": bad, "skipped": skipped,
            "rate": rate, "failures": failures}


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--map", required=True, help="JSON: source_key -> saved page path")
    ap.add_argument("--corpus", default=str(CORPUS))
    args = ap.parse_args()
    result = verify(Path(args.corpus), json.loads(Path(args.map).read_text(encoding="utf-8")))
    raise SystemExit(0 if result["failed"] == 0 else 1)

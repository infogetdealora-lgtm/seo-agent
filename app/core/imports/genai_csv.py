"""Import a Search Console "Generative AI performance" export (CSV/TSV).

Why this exists: the generative AI report is UI-only (its export button is the
only way out; the Search Analytics API has no generative-AI dimension). So the
app imports the exported file instead of pulling it.

Design rules:
- Never invent column names. The mapper scores every header against a keyword
  set and reports what it matched and what it ignored, so the user can see the
  mapping before anything is stored.
- No database access here: the caller previews, confirms, then stores.
- Numbers are parsed leniently: the report writes "~" and "-" for
  unavailable values, and the download turns them into zeros.
"""
from __future__ import annotations

import csv
import io
from dataclasses import dataclass, field

MAX_ROWS = 20000

# header keyword -> canonical field. First match wins, longest keyword first.
FIELDS = {
    "date": ("date", "day", "تاريخ"),
    "query": ("query", "queries", "keyword", "search term", "استعلام", "كلمة"),
    "page": ("page", "url", "landing", "صفحة", "رابط"),
    "impressions": ("impression", "impress", "ظهور", "مرات الظهور"),
    "clicks": ("click", "نقرات", "نقر"),
    "ctr": ("ctr", "click through", "نسبة النقر"),
    "position": ("position", "rank", "ترتيب", "موضع"),
    "ai_feature": ("feature", "appearance", "surface", "ميزة", "نوع الظهور"),
}

REQUIRED = ("impressions",)

# A day with no clicks and no impressions is not signal: the report fills the
# date range with zeros and those rows must not be stored (owner instruction).
def _empty(item: dict) -> bool:
    return not item.get("clicks") and not item.get("impressions")


class ImportError_(Exception):
    """Raised with a user-safe message; the raw file text is never echoed."""


@dataclass
class Mapping:
    columns: dict = field(default_factory=dict)   # canonical -> header index
    headers: list = field(default_factory=list)
    ignored: list = field(default_factory=list)

    def as_dict(self) -> dict:
        return {"columns": {k: self.headers[i] for k, i in self.columns.items()},
                "ignored": self.ignored}


@dataclass
class ImportResult:
    mapping: Mapping
    rows: list = field(default_factory=list)
    skipped: int = 0

    def as_dict(self) -> dict:
        return {"mapping": self.mapping.as_dict(), "count": len(self.rows),
                "skipped": self.skipped, "preview": self.rows[:5]}


def decode(raw: bytes) -> str:
    """Excel writes a BOM; Arabic exports are usually UTF-8 or Windows-1256."""
    for enc in ("utf-8-sig", "utf-16", "cp1256", "latin-1"):
        try:
            return raw.decode(enc)
        except (UnicodeDecodeError, UnicodeError):
            continue
    raise ImportError_("unreadable file encoding")


def _sniff(text: str) -> csv.Dialect:
    head = text[:4096]
    try:
        return csv.Sniffer().sniff(head, delimiters=",;\t")
    except csv.Error:
        class _D(csv.excel):
            delimiter = ","
        return _D


def map_headers(headers: list[str]) -> Mapping:
    m = Mapping(headers=list(headers))
    low = [(h or "").strip().lower() for h in headers]
    used: set[int] = set()
    for field_name, keys in FIELDS.items():
        best, best_len = None, 0
        for i, h in enumerate(low):
            if i in used or not h:
                continue
            for k in keys:
                if k in h and len(k) > best_len:
                    best, best_len = i, len(k)
        if best is not None:
            m.columns[field_name] = best
            used.add(best)
    m.ignored = [headers[i] for i in range(len(headers)) if i not in used]
    return m


def _num(cell: str) -> float:
    s = (cell or "").strip().replace(",", "").replace("%", "")
    if s in ("", "-", "~", "—"):
        return 0.0
    try:
        return float(s)
    except ValueError:
        return 0.0


def parse(raw: bytes) -> ImportResult:
    text = decode(raw)
    dialect = _sniff(text)
    reader = csv.reader(io.StringIO(text), dialect)
    try:
        headers = next(reader)
    except StopIteration:
        raise ImportError_("empty file")

    mapping = map_headers(headers)
    missing = [f for f in REQUIRED if f not in mapping.columns]
    if missing:
        raise ImportError_("missing required columns: " + ", ".join(missing))

    res = ImportResult(mapping=mapping)
    for row in reader:
        if len(res.rows) >= MAX_ROWS:
            break
        if not any((c or "").strip() for c in row):
            continue
        if len(row) < len(headers):
            res.skipped += 1
            continue
        item = {}
        for field_name, idx in mapping.columns.items():
            cell = row[idx] if idx < len(row) else ""
            item[field_name] = cell.strip() if field_name in ("date", "query", "page", "ai_feature") \
                else _num(cell)
        if _empty(item):
            res.skipped += 1
            continue
        res.rows.append(item)
    return res


def totals(result: ImportResult) -> dict:
    """Sum what the file gives, so a preview can show scale before storing."""
    imps = sum(r.get("impressions", 0) for r in result.rows)
    clicks = sum(r.get("clicks", 0) for r in result.rows)
    return {"rows": len(result.rows), "impressions": int(imps), "clicks": int(clicks)}

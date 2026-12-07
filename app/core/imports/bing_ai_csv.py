"""Import a Bing Webmaster Tools "AI Performance" export (research plan 2.2).

Why this exists: Bing's AI Performance report (citations, cited pages, and the
grounding queries behind them) is UI-only. Microsoft documents no API for it,
its Q&A answers say there is none yet, and the only way out is the report's own
CSV/Excel download. So the app imports the downloaded file, exactly like
Search Console's generative-AI report.

Design rules:
- Never invent column names. The export's headers are not documented anywhere
  Microsoft publishes, so the mapper scores each header against a keyword set
  and, when it cannot find a date column, refuses the file and hands the
  headers back. The page prints them, so the next upload can be matched to the
  real export instead of a guess.
- No database access here: the caller decides what to store.
- Numbers are parsed leniently ("1,204", "12%", "~", "-"), and an empty row is
  skipped rather than stored as a zero.
"""
from __future__ import annotations

import csv
import io
from dataclasses import dataclass, field

MAX_ROWS = 20000

# canonical field -> header keywords, longest keyword wins. Both languages,
# because the report is localised and the owner exports in Arabic sometimes.
FIELDS = {
    "date": ("date", "day", "تاريخ", "اليوم"),
    "citations": ("total citations", "citations", "citation count",
                  "عدد الاستشهادات", "الاستشهادات"),
    "cited_pages": ("average cited pages", "cited pages", "pages cited",
                    "الصفحات المستشهد بها", "صفحات مستشهد بها"),
    "query": ("grounding quer", "grounding", "query", "intent", "topic",
              "استعلام", "الموضوع", "النية"),
}

REQUIRED = ("date",)


class Unsupported(Exception):
    """Raised when the file is not a recognisable AI Performance export.

    Carries the headers it saw and the fields it did map, so the page can say
    what to look for instead of a generic failure."""

    def __init__(self, headers: list, mapped: dict):
        super().__init__("unsupported headers")
        self.headers = list(headers)
        self.mapped = dict(mapped)


@dataclass
class Result:
    headers: list = field(default_factory=list)
    mapped: dict = field(default_factory=dict)     # canonical -> header text
    ignored: list = field(default_factory=list)
    rows: list = field(default_factory=list)
    skipped: int = 0

    def as_dict(self) -> dict:
        return {"headers": self.headers, "mapped": self.mapped,
                "ignored": self.ignored, "count": len(self.rows),
                "skipped": self.skipped}


def decode(raw: bytes) -> str:
    """Excel writes a BOM; Arabic exports are usually UTF-8 or Windows-1256."""
    for enc in ("utf-8-sig", "utf-16", "cp1256", "latin-1"):
        try:
            return raw.decode(enc)
        except (UnicodeDecodeError, UnicodeError):
            continue
    raise Unsupported([], {})


def _sniff(text: str) -> csv.Dialect:
    try:
        return csv.Sniffer().sniff(text[:4096], delimiters=",;\t")
    except csv.Error:
        class _D(csv.excel):
            delimiter = ","
        return _D


def map_headers(headers: list) -> dict:
    """canonical field -> header text, by longest matching keyword."""
    low = [(h or "").strip().lower() for h in headers]
    used: set = set()
    mapped: dict = {}
    for name, keys in FIELDS.items():
        best, best_len = None, 0
        for i, h in enumerate(low):
            if i in used or not h:
                continue
            for k in keys:
                if k in h and len(k) > best_len:
                    best, best_len = i, len(k)
        if best is not None:
            mapped[name] = headers[best]
            used.add(best)
    return mapped


def _num(cell: str) -> int:
    s = (cell or "").strip().replace(",", "").replace("%", "").replace("\u066c", "")
    if s in ("", "-", "~", "—", "n/a", "N/A"):
        return 0
    try:
        return int(round(float(s)))
    except ValueError:
        return 0


def parse(raw: bytes) -> Result:
    text = decode(raw)
    reader = csv.reader(io.StringIO(text), _sniff(text))
    rows = list(reader)
    if not rows:
        raise Unsupported([], {})
    headers = [(h or "").strip() for h in rows[0]]
    mapped = map_headers(headers)
    missing = [f for f in REQUIRED if f not in mapped]
    if missing:
        raise Unsupported(headers, mapped)
    idx = {name: headers.index(h) for name, h in mapped.items()}
    out = Result(headers=headers, mapped=mapped,
                 ignored=[h for h in headers if h and h not in mapped.values()])
    for row in rows[1:]:
        if len(out.rows) >= MAX_ROWS:
            break
        if not any((c or "").strip() for c in row):
            continue
        date = (row[idx["date"]] if idx["date"] < len(row) else "").strip()
        if not date:
            out.skipped += 1
            continue
        query = (row[idx["query"]] if "query" in idx and idx["query"] < len(row) else "").strip()
        citations = _num(row[idx["citations"]] if "citations" in idx and idx["citations"] < len(row) else "")
        pages = _num(row[idx["cited_pages"]] if "cited_pages" in idx and idx["cited_pages"] < len(row) else "")
        if not citations and not pages and not query:
            out.skipped += 1
            continue
        out.rows.append({"date": date[:10], "query": query[:300],
                         "citations": citations, "cited_pages": pages})
    return out

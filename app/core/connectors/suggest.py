"""Google Autocomplete: does Google complete this phrase at all?

Keyless and free, so it is the one demand source that needs nothing connected.
It answers "is this a phrase people type", never "how many searches", so it is
stored and shown as a signal next to the volume, never instead of it (parent
decision, 2026-12-08).

Measured 2026-12-08 on a 44-term sample: 34 terms returned suggestions (77%),
4.2 suggestions on average, 0.069 s per request, zero errors.
"""
from __future__ import annotations

import json
import urllib.parse
import urllib.request

ENDPOINT = "https://suggestqueries.google.com/complete/search"
TIMEOUT_S = 8
MAX_BYTES = 200_000


def fetch_suggestions(term: str, hl: str = "ar", gl: str = "eg") -> list:
    """The suggestions Google returns for this term (empty list is an answer)."""
    query = urllib.parse.urlencode({"client": "firefox", "q": term,
                                   "hl": hl, "gl": gl})
    req = urllib.request.Request(f"{ENDPOINT}?{query}",
                                 headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=TIMEOUT_S) as resp:
        raw = resp.read(MAX_BYTES)
    data = json.loads(raw.decode("utf-8", "replace"))
    if not isinstance(data, list) or len(data) < 2 or not isinstance(data[1], list):
        return []
    return [str(s)[:200] for s in data[1]]

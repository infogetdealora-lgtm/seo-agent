"""BM25 over the knowledge-base rules. Pure Python, no dependencies.

Chosen over embeddings on purpose: the app runs on a 512MB instance, and a
BM25 index for a few hundred rules is a handful of dicts (tens of kilobytes).
It answers the question the app actually asks — "which rules bear on this
page or this question" — where the rule text and the source quote share the
vocabulary of the page.
"""
from __future__ import annotations

import math
from collections import Counter


class BM25:
    """Okapi BM25 (k1=1.5, b=0.75) with a pre-built term index."""

    def __init__(self, docs: list[list[str]], k1: float = 1.5, b: float = 0.75):
        self.k1 = k1
        self.b = b
        self.docs = docs
        self.n = len(docs)
        self.lengths = [len(d) for d in docs]
        self.avgdl = (sum(self.lengths) / self.n) if self.n else 0.0
        self.counts = [Counter(d) for d in docs]
        self.df: Counter = Counter()
        for c in self.counts:
            self.df.update(c.keys())
        self.idf = {t: math.log(1 + (self.n - df + 0.5) / (df + 0.5))
                    for t, df in self.df.items()}

    def scores(self, query_tokens: list[str]) -> list[float]:
        """One score per document, in document order."""
        out = [0.0] * self.n
        if not self.n:
            return out
        norm = self.k1 * (1 - self.b)
        for term in set(query_tokens):
            idf = self.idf.get(term)
            if idf is None:  # a term no rule contains contributes nothing
                continue
            for i, counts in enumerate(self.counts):
                f = counts.get(term)
                if not f:
                    continue
                dl = self.lengths[i] or 1
                out[i] += idf * (f * (self.k1 + 1)) / (f + norm + self.k1 * self.b * dl / (self.avgdl or 1))
        return out

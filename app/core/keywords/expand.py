"""Keyword expansion from our own Search Console queries (item 83).

The idea list has to come from data we already own: `gsc_queries` holds what
people actually typed to reach the project, so the expansion is a re-combination
of real phrases, never an invented keyword. Three steps:

1. tokenize every query, drop Arabic stopwords and one-letter noise;
2. count the words and word pairs that survive, weighted by impressions, so a
   phrase people see a lot outranks a phrase they saw once;
3. emit ideas: the top pairs as they are, the top pairs behind a question word
   ("هل", "كيف", ...) because those are what people type when they are still
   choosing, and the strongest single word alone as a short-tail idea.

advertools is used when it is installed (its `word_frequency` is the same count
with more polish), and a plain Counter does the same job when it is not: the
512MB instance cannot be made to depend on pandas for one counter.
"""
import datetime as dt
import re
from collections import Counter

try:  # optional: see the module docstring
    import advertools as _adv
except Exception:  # noqa: BLE001 - absent is a supported state
    _adv = None

from app.db.models import GscQuery

WINDOW_DAYS = 90
MIN_SUPPORT = 2          # a phrase seen once is noise, not an idea
MAX_IDEAS = 60

# Arabic stopwords we maintain ourselves: advertools ships English only, and a
# keyword list that keeps "من" and "على" is worthless.
AR_STOPWORDS = frozenset("""
من في على عن إلى الى مع هذا هذه ذلك تلك التي الذي الذين اللاتي هو هي هم هن أنا أنت
أن ان إن كان كانت يكون تكون لا لم لن ما ماذا متى أين اين كيف لماذا هل قد كل بعض غير
بين عند لدى حتى إذا اذا أو او ثم بل لكن أيضا ايضا جدا جداً فقط نحو خلال بعد قبل فوق
تحت أمام خلف حول ضد دون بدون سوى كما أي اي به بها له لها لهم فيه فيها منه منها عليه
عليها إليه إليها نحن أنتم أنتن كنت كنتي كانوا سوف سوي ليس ليست هناك هنا الآن الان
""".split())

# What a person types when they are still looking: our own pattern, because
# advertools only counts "?" and Arabic questions rarely carry one.
QUESTION_WORDS = ("هل", "كيف", "إزاي", "ازاي", "ليه", "ليش", "أفضل", "افضل",
                  "أرخص", "ارخص", "كام", "متى", "فين", "إيه", "ايه")
_WORD_RE = re.compile(r"[^\w\u0600-\u06FF]+", re.UNICODE)
_HARAKAT_RE = re.compile(r"[\u064B-\u0652\u0670\u0640]")


def _norm_word(w: str) -> str:
    """One word, normalised the same way `normalize()` normalises a phrase."""
    n = _WORD_RE.sub(" ", _HARAKAT_RE.sub("", w.lower())).strip()
    return (n.replace("أ", "ا").replace("إ", "ا").replace("آ", "ا")
             .replace("ى", "ي").replace("ة", "ه"))


# The pattern is applied to normalised text, so the words are normalised too:
# "متى" becomes "متي" there, and an unnormalised list would miss it.
QUESTION_WORDS = tuple(sorted({_norm_word(w) for w in QUESTION_WORDS}))

# Compiled after the normalised list, or "متى" would never match "متي".
QUESTION_RE = re.compile(
    r"(?:^|\s)(" + "|".join(QUESTION_WORDS) + r")(?:\s|$)", re.UNICODE)


def normalize(text: str) -> str:
    """Lowercase, strip diacritics and unify the alef/ya/ta-marbuta forms."""
    s = _HARAKAT_RE.sub("", (text or "").lower())
    s = (s.replace("أ", "ا").replace("إ", "ا").replace("آ", "ا")
          .replace("ى", "ي").replace("ة", "ه"))
    return _WORD_RE.sub(" ", s)


def _norm_stopwords(words) -> frozenset:
    """Stopwords are compared after normalisation, so they are normalised too."""
    return frozenset(n for n in (_norm_word(w) for w in words) if n)


AR_STOPWORDS = _norm_stopwords(AR_STOPWORDS)


def tokens(text: str) -> list[str]:
    """Words worth counting: no stopwords, nothing shorter than two letters."""
    return [w for w in normalize(text).split()
            if len(w) > 1 and w not in AR_STOPWORDS]


def is_question(query: str) -> bool:
    return bool(QUESTION_RE.search(normalize(query)))


def _pairs(words: list[str]) -> list[str]:
    return [" ".join(words[i:i + 2]) for i in range(len(words) - 1)]


def count_terms(queries: list[tuple[str, int]]) -> Counter:
    """Impression-weighted counts of single words and word pairs.

    `queries` is [(query, impressions)]. A phrase's weight is the sum of the
    impressions of the queries it came from: the number means "how many times
    people saw this phrase", which is the only weight we can defend.
    """
    single, pair = Counter(), Counter()
    for query, impressions in queries:
        weight = max(int(impressions or 0), 1)
        words = tokens(query)
        for w in words:
            single[w] += weight
        for p in _pairs(words):
            pair[p] += weight
    if _adv is not None and queries:
        # Same counting, advertools' implementation, kept honest by the tests
        # that run both paths and compare.
        try:
            import pandas as pd
            text = "\n".join(q for q, _ in queries if q)
            freq = _adv.word_frequency(text, rm_words=list(AR_STOPWORDS))
            for _, row in freq.iterrows():
                w = str(row["word"])
                if len(w) > 1 and w in single:
                    single[w] = max(single[w], int(row["abs_freq"]))
        except Exception:  # noqa: BLE001 - the Counter above is the answer
            pass
    out = Counter()
    for w, c in single.items():
        out[w] = c
    for p, c in pair.items():
        out[p] = c
    return out


def build_ideas(queries: list[tuple[str, int]], max_ideas: int = MAX_IDEAS) -> list[dict]:
    """Ideas from the counted terms: pairs, question forms, short tail."""
    counts = count_terms(queries)
    support = Counter()
    for query, _ in queries:
        seen = set()
        for t in tokens(query) + _pairs(tokens(query)):
            if t in seen:
                continue
            seen.add(t)
            support[t] += 1

    ideas, used = [], set()

    def add(keyword: str, source: str, score: float, sup: int):
        if not keyword or keyword in used or len(ideas) >= max_ideas:
            return
        used.add(keyword)
        ideas.append({"keyword": keyword, "source": source,
                      "score": round(float(score), 1), "support": int(sup)})

    pairs = [(t, c) for t, c in counts.items() if " " in t]
    pairs.sort(key=lambda x: (-x[1], x[0]))
    for term, weight in pairs:
        if support[term] < MIN_SUPPORT:
            continue
        add(term, "gsc_pair", weight, support[term])

    # "هل X" and "أفضل X" are grammatical on a noun phrase; "كيف X" is not,
    # so it stays in the detector below and out of the generator.
    question_pairs = [t for t, _ in pairs if support[t] >= MIN_SUPPORT][:20]
    for term in question_pairs:
        for qw in ("هل", "أفضل"):
            add(f"{qw} {term}", "gsc_question", counts[term] * 0.6, support[term])

    singles = [(t, c) for t, c in counts.items() if " " not in t]
    singles.sort(key=lambda x: (-x[1], x[0]))
    for term, weight in singles[:15]:
        if support[term] < MIN_SUPPORT:
            continue
        add(term, "gsc_short", weight * 0.5, support[term])

    ideas.sort(key=lambda i: (-i["score"], i["keyword"]))
    return ideas[:max_ideas]


def load_queries(db, project_id: int, today=None, days: int = WINDOW_DAYS):
    """[(query, impressions)] over the window, summed across dates and pages."""
    today = today or dt.date.today()
    since = dt.datetime.combine(today - dt.timedelta(days=days), dt.time.min)
    rows = (db.query(GscQuery.query, GscQuery.impressions)
            .filter(GscQuery.project_id == project_id,
                    GscQuery.date >= since,
                    GscQuery.query.isnot(None)).all())
    total = Counter()
    for q, imp in rows:
        total[q] += int(imp or 0)
    return [(q, n) for q, n in total.items() if q]


def expand(db, project_id: int, today=None, max_ideas: int = MAX_IDEAS) -> list[dict]:
    """The whole pipeline: our queries in, idea rows out (not saved here)."""
    queries = load_queries(db, project_id, today=today)
    if not queries:
        return []
    return build_ideas(queries, max_ideas=max_ideas)

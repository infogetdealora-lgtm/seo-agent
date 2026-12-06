"""Tokeniser for the knowledge base (Arabic-first).

The corpus is bilingual and mostly Arabic, so the normalisation is the Arabic
one: strip tashkeel and tatweel, unify the alef/ya/ta-marbuta forms that people
type inconsistently, then split on anything that is not a letter or a digit.
A query typed without hamza has to reach a rule written with it.
"""
from __future__ import annotations

import re
import unicodedata

_DIACRITICS = re.compile(r"[\u0610-\u061A\u064B-\u065F\u0670\u06D6-\u06ED]")
_WORD = re.compile(r"[0-9a-z\u0600-\u06FF]+")

# Words that carry no retrieval signal in either language. Kept deliberately
# short: a word that matters (لا، مش، غير) is never dropped. The set is
# normalised the same way the text is, or «على» would survive as «علي».
_RAW_STOPWORDS = """
من في على عن الى إلى ان أن إن او أو ثم قد كان يكون كل بعد قبل بين حتى مع
هو هي هم هذا هذه ذلك تلك التي الذي الذين ما لا لم لن قد عند لدى منذ غير
the a an and or of to in on for is are was were be been with that this it
as by at from into than then there their its not no
"""

_UNIFY = str.maketrans({
    "أ": "ا", "إ": "ا", "آ": "ا", "ٱ": "ا",
    "ى": "ي", "ة": "ه", "ؤ": "و", "ئ": "ي", "گ": "ك", "پ": "ب",
})


def normalize(text: str) -> str:
    """Lowercase, de-diacritic, unify letter shapes. Never returns None."""
    out = unicodedata.normalize("NFKC", text or "").lower()
    out = _DIACRITICS.sub("", out).replace("\u0640", "")
    return out.translate(_UNIFY)


STOPWORDS = frozenset(normalize(w) for w in _RAW_STOPWORDS.split())


def tokenize(text: str) -> list[str]:
    """Tokens worth indexing: 2+ characters, no stopwords, normalised.

    Arabic writes the definite article as a «ال» prefix and drops it just as
    freely, so «التباين» in a question has to reach a rule written «تباين».
    Both forms are indexed; the bare form is only added when the word is long
    enough to still mean something without the prefix.
    """
    out: list[str] = []
    for token in _WORD.findall(normalize(text)):
        if len(token) < 2 or token in STOPWORDS:
            continue
        out.append(token)
        if len(token) >= 5 and token.startswith("ال"):
            bare = token[2:]
            if bare not in STOPWORDS and bare not in out:
                out.append(bare)
    return out


# Query expansion for the words a site owner uses but a rule does not have to.
# Applied to the QUERY only: the index keeps the rule's own vocabulary, and a
# question about a «بطيء» site still reaches the Core Web Vitals rules, which
# are written in metric names. Keep this list short and intent-shaped; a wide
# thesaurus would pull unrelated rules into every answer.
SYNONYMS = {
    "بطيء": ["سرعه", "اداء", "performance", "lcp", "cls", "inp"],
    "بطيئه": ["سرعه", "اداء", "performance", "lcp", "cls", "inp"],
    "بطئ": ["سرعه", "اداء", "performance", "lcp", "cls", "inp"],
    "سرعه": ["performance", "lcp", "cls", "inp"],
    "اداء": ["performance", "lcp", "cls", "inp"],
    "صوره": ["image", "alt"],
    "صور": ["image", "alt"],
    "رابط": ["link", "links"],
    "روابط": ["link", "links"],
    "مكسور": ["broken", "404"],
    "مكسوره": ["broken", "404"],
    "خريطه": ["sitemap"],
    "مكرر": ["duplicate"],
    "مكرره": ["duplicate"],
    "عناوين": ["title", "h1"],
    "كاتب": ["author", "byline"],
    "خبره": ["experience", "eeat"],
    "ثقه": ["trust", "eeat"],
    "تحديث": ["date", "fresh"],
    "فجوات": ["gap"],
    "اسماء": ["اسم", "sitename", "website"],
    "الاسماء": ["اسم", "sitename", "website"],
    "للاسماء": ["اسم", "sitename", "website"],
    "لاسماء": ["اسم", "sitename", "website"],
}


def expand(tokens: list[str]) -> list[str]:
    """The query tokens plus the intent words this corpus spells differently."""
    extra: list[str] = []
    for t in tokens:
        extra.extend(SYNONYMS.get(t, ()))
    return tokens + [t for t in extra if t not in tokens]

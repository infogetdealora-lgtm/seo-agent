"""Does the structured data say the same thing the page says?

Knowledge base rule R77 (Google: structured data must match the visible
content) is about disagreement, not absence: a price, a rating, a review count
or a date that lives in JSON-LD and nowhere in the text a visitor can read is
the exact shape of a manual action.

The module is pure: it takes the JSON-LD items and the page's visible text and
returns the claims it could read, the ones it could not find, and -- separately
-- the reason it could not judge at all. "Cannot tell" is never reported as a
mismatch.
"""
import re

# Arabic-Indic and Persian digits, so a price written in Arabic numerals still
# matches the Latin number in the markup.
_DIGITS = str.maketrans("\u0660\u0661\u0662\u0663\u0664\u0665\u0666\u0667\u0668\u0669"
                        "\u06f0\u06f1\u06f2\u06f3\u06f4\u06f5\u06f6\u06f7\u06f8\u06f9",
                        "01234567890123456789")

_MONTHS = ["january", "february", "march", "april", "may", "june", "july",
           "august", "september", "october", "november", "december"]

# The product is Arabic-first, so a date written the way an Arabic page writes
# it must match too (with and without the hamza, which is the common split).
_MONTHS_AR = [
    ["يناير"], ["فبراير"], ["مارس"], ["أبريل", "ابريل"], ["مايو"], ["يونيو"],
    ["يوليو", "يوليه"], ["أغسطس", "اغسطس"], ["سبتمبر"], ["أكتوبر", "اكتوبر"],
    ["نوفمبر"], ["ديسمبر"],
]

# Fields worth comparing: what a search engine reads out of the markup as a
# fact about the page. Everything else (names, descriptions) is text, not a
# number a reader can check at a glance.
_PRICE_KEYS = ("price", "lowPrice", "highPrice")
_RATING_KEYS = ("ratingValue",)
_COUNT_KEYS = ("reviewCount", "ratingCount", "commentCount")
_DATE_KEYS = ("datePublished", "dateModified", "uploadDate")

_MIN_TEXT_WORDS = 10


def _ar(s: str) -> str:
    return (s or "").translate(_DIGITS)


def norm_number(raw) -> str | None:
    """'EGP 1,299.00' -> '1299', '4.80' -> '4.8', '12' -> '12'."""
    if raw is None or isinstance(raw, bool):
        return None
    s = _ar(str(raw)).strip()
    m = re.search(r"-?\d[\d\s,\u00a0]*\.?\d*", s)
    if not m:
        return None
    token = re.sub(r"[\s,\u00a0]", "", m.group(0))
    try:
        num = float(token)
    except ValueError:
        return None
    if num == int(num):
        return str(int(num))
    return ("%f" % num).rstrip("0").rstrip(".")


def _walk(node, out, depth=0):
    """Every dict in the JSON-LD tree, @graph members included."""
    if depth > 8:
        return
    if isinstance(node, list):
        for item in node:
            _walk(item, out, depth + 1)
    elif isinstance(node, dict):
        out.append(node)
        for key in ("@graph", "offers", "aggregateRating", "review", "itemOffered",
                    "priceSpecification", "mainEntity", "hasVariant"):
            if key in node:
                _walk(node[key], out, depth + 1)


def claims(items) -> list[dict]:
    """The numeric claims in the markup: [{'field', 'raw', 'value'}]."""
    nodes: list[dict] = []
    _walk(items or [], nodes)
    found: list[dict] = []
    seen: set[tuple[str, str]] = set()
    for node in nodes:
        for key in _PRICE_KEYS + _RATING_KEYS + _COUNT_KEYS:
            if key in node and not isinstance(node[key], (dict, list)):
                val = norm_number(node[key])
                if val is None:
                    continue
                field = "price" if key in _PRICE_KEYS else (
                    "rating" if key in _RATING_KEYS else "count")
                if (field, val) in seen:
                    continue
                seen.add((field, val))
                found.append({"field": field, "raw": str(node[key]), "value": val})
        for key in _DATE_KEYS:
            raw = node.get(key)
            if not isinstance(raw, str):
                continue
            m = re.match(r"(\d{4})-(\d{2})-(\d{2})", _ar(raw).strip())
            if not m:
                continue
            iso = "%s-%s-%s" % m.groups()
            if ("date", iso) in seen:
                continue
            seen.add(("date", iso))
            found.append({"field": "date", "raw": raw[:32], "value": iso})
    return found


def _number_in_text(value: str, text: str) -> bool:
    # 4.8 must not match 4.85, and 1299 must not match 12990.
    pattern = r"(?<![\d.,])" + re.escape(value) + r"(?![\d])"
    if re.search(pattern, text) is not None:
        return True
    # A page writes 1,299 where the markup writes 1299: compare the same number
    # with its thousands separators removed too.
    flat = re.sub(r"(?<=\d),(?=\d)", "", text)
    return flat != text and re.search(pattern, flat) is not None


def _date_in_text(iso: str, text: str) -> bool:
    year, month, day = iso.split("-")
    forms = [iso]
    try:
        mi = int(month) - 1
        name = _MONTHS[mi]
        d = str(int(day))
        forms += [
            f"{d} {name} {year}", f"{name} {d} {year}",
            f"{name} {d}, {year}", f"{d} {name}, {year}",
            f"{day}/{month}/{year}", f"{d}/{month}/{year}",
            f"{day}.{month}.{year}", f"{d}.{month}.{year}",
            f"{day}-{month}-{year}", f"{d}-{month}-{year}",
        ]
        for ar_name in _MONTHS_AR[mi]:
            forms += [f"{d} {ar_name} {year}", f"{ar_name} {d} {year}",
                      f"{ar_name} {d}، {year}"]
    except (ValueError, IndexError):
        pass
    return any(f in text for f in forms)


def compare(items, text: str) -> dict:
    """Compare the markup's numeric claims with the page's visible text.

    Returns {'claims': int, 'unmatched': [...], 'unknown': reason|None}.
    `unknown` is set only when there is nothing to compare or no text to
    compare against; an unmatched claim is a finding, never a guess.
    """
    found = claims(items)
    if not found:
        return {"claims": 0, "unmatched": [], "unknown": "no_comparable_claims"}
    body = _ar(text or "")
    if len(body.split()) < _MIN_TEXT_WORDS:
        # The text a crawler can read is too thin to judge (JS-heavy page, or
        # a page whose content never reached the static HTML).
        return {"claims": len(found), "unmatched": [], "unknown": "text_too_thin"}
    lowered = body.lower()
    unmatched = []
    for claim in found:
        hit = (_date_in_text(claim["value"], lowered) if claim["field"] == "date"
               else _number_in_text(claim["value"], body))
        if not hit:
            unmatched.append(claim)
    return {"claims": len(found), "unmatched": unmatched, "unknown": None}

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
import datetime as dt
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
            # datePublished is a fact a reader can see («نُشر في …»);
            # dateModified and uploadDate are metadata Google reads from the
            # markup, and a page is not obliged to print them. A missing
            # modified date is «cannot tell», not «the page disagrees».
            found.append({"field": "date", "raw": raw[:32], "value": iso,
                          "dates": claim_dates(raw),
                          "soft": key != "datePublished"})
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


# Every month name the product meets on a real page: English full names and the
# Arabic ones, with the hamza splits an Arabic CMS actually stores.
_MONTH_LOOKUP: dict[str, int] = {}
for _i, _name in enumerate(_MONTHS, start=1):
    _MONTH_LOOKUP[_name] = _i
for _i, _names in enumerate(_MONTHS_AR, start=1):
    for _name in _names:
        _MONTH_LOOKUP[_name] = _i
# The month that appears in prose without a day still says which month the page
# is talking about, and a JSON-LD datePublished inside that month does not
# disagree with it (couponatkom writes «ديسمبر 2026» under the offer).
_MONTH_NAMES_RE = "|".join(sorted((re.escape(n) for n in _MONTH_LOOKUP),
                                 key=len, reverse=True))

_DT_RE = re.compile(
    r"(\d{4})-(\d{1,2})-(\d{1,2})"
    r"(?:[T ](\d{1,2}):(\d{2})(?::(\d{2}))?(?:\.\d+)?)?"
    r"\s*(Z|[+-]\d{2}:?\d{2})?", re.I)


def claim_dates(raw) -> list[tuple[int, int, int]]:
    """The calendar dates a JSON-LD date string can honestly mean.

    A value like 2026-12-05T02:36:36+00:00 is two days at once: the wall-clock
    day the string states and the UTC day. Either one appearing on the page is
    agreement — a reader in Cairo and a reader in UTC both see the same offer
    (parent, 2026-12-13).
    """
    s = _ar(str(raw or "")).strip()
    m = _DT_RE.match(s)
    if not m:
        return []
    y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
    try:
        base = dt.datetime(y, mo, d, int(m.group(4) or 0), int(m.group(5) or 0),
                           int(m.group(6) or 0), tzinfo=dt.timezone.utc)
    except ValueError:
        return []
    out = {(y, mo, d)}
    tz = (m.group(7) or "").upper()
    if tz and tz != "Z":
        try:
            sign = 1 if tz[0] == "+" else -1
            offset = sign * (int(tz[1:3]) * 60 + int(tz[-2:]))
            local = base + dt.timedelta(minutes=offset)
            out.add((local.year, local.month, local.day))
        except ValueError:
            pass
    return sorted(out)


def _text_dates(text: str) -> tuple[set, set]:
    """Every date the visible text states: (full dates, year+month pairs)."""
    t = _ar(text or "").lower()
    full: set[tuple[int, int, int]] = set()
    month_only: set[tuple[int, int]] = set()
    for m in re.finditer(r"(?<!\d)(\d{4})-(\d{1,2})-(\d{1,2})(?!\d)", t):
        y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
        if 1 <= mo <= 12 and 1 <= d <= 31:
            full.add((y, mo, d))
    # 05/12/2026 and 12.05.2026: which number is the day is the page's habit,
    # so both readings count as long as one of them is a real date.
    for m in re.finditer(r"(?<!\d)(\d{1,2})[/.\-](\d{1,2})[/.\-](\d{4})(?!\d)", t):
        a, b, y = int(m.group(1)), int(m.group(2)), int(m.group(3))
        for d, mo in ((a, b), (b, a)):
            if 1 <= mo <= 12 and 1 <= d <= 31:
                full.add((y, mo, d))
    if _MONTH_NAMES_RE:
        # 5 ديسمبر 2026 · 5 December 2026 · 5 من ديسمبر 2026
        for m in re.finditer(
                rf"(?<!\d)(\d{{1,2}})\s*(?:من\s+)?({_MONTH_NAMES_RE})\s*[,،]?\s*(\d{{4}})",
                t):
            d, name, y = int(m.group(1)), m.group(2), int(m.group(3))
            mo = _MONTH_LOOKUP.get(name)
            if mo and 1 <= d <= 31:
                full.add((y, mo, d))
        # ديسمبر 5, 2026 · December 5, 2026
        for m in re.finditer(
                rf"({_MONTH_NAMES_RE})\s*(\d{{1,2}})\s*[,،]?\s*(\d{{4}})", t):
            name, d, y = m.group(1), int(m.group(2)), int(m.group(3))
            mo = _MONTH_LOOKUP.get(name)
            if mo and 1 <= d <= 31:
                full.add((y, mo, d))
        # ديسمبر 2026 · 2026 ديسمبر — the month without a day
        for m in re.finditer(rf"({_MONTH_NAMES_RE})\s*[,،]?\s*(\d{{4}})", t):
            mo, y = _MONTH_LOOKUP.get(m.group(1)), int(m.group(2))
            if mo:
                month_only.add((y, mo))
        for m in re.finditer(rf"(\d{{4}})\s*[,،]?\s*({_MONTH_NAMES_RE})", t):
            y, mo = int(m.group(1)), _MONTH_LOOKUP.get(m.group(2))
            if mo:
                month_only.add((y, mo))
    return full, month_only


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
    full_dates, month_only = _text_dates(body)
    no_date_text = not (full_dates or month_only)
    unmatched = []
    unverified_dates = 0
    for claim in found:
        if claim["field"] == "date":
            cands = claim.get("dates") or claim_dates(claim.get("raw"))
            hit = (any(c in full_dates for c in cands)
                   or any((c[0], c[1]) in month_only for c in cands))
            if not hit and (no_date_text or claim.get("soft")):
                # The page states no date anywhere: that is «cannot tell», not
                # a disagreement. Reporting it as a mismatch is what made 36
                # healthy pages look broken (parent, 2026-12-13).
                unverified_dates += 1
                continue
        else:
            hit = _number_in_text(claim["value"], body)
        if not hit:
            unmatched.append(claim)
    unknown = "no_date_in_text" if (unverified_dates and not unmatched) else None
    return {"claims": len(found), "unmatched": unmatched, "unknown": unknown}

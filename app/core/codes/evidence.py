"""Evidence dates for published coupon codes.

The audit answers "is this code still backed by fresh evidence?". It never
answers "does this code work at checkout". Three tiers, strongest first:

  tested     a cart-screenshot proof block with its own date and total
  updated    the page-level "last updated" date only
  unverified no date at all

Zuhoor's own automated check date is stored on the check row and is
deliberately NOT counted as verification: a page can answer 200 for a year
while the code behind it is dead. Only a recorded cart/payment test or the
store itself can support the word "active" / "tested" in a report.
"""
import datetime as dt
import re

STALE_DAYS = 30      # older than this: "code is stale" alert
ESCALATE_DAYS = 45   # older than this: needs a fresh cart test before it stays

_AR_MONTHS = {
    "يناير": 1, "فبراير": 2, "مارس": 3, "أبريل": 4, "ابريل": 4,
    "مايو": 5, "يونيو": 6, "يوليو": 7, "أغسطس": 8, "اغسطس": 8,
    "سبتمبر": 9, "أكتوبر": 10, "اكتوبر": 10, "نوفمبر": 11, "ديسمبر": 12,
}
_EN_MONTHS = {
    "january": 1, "february": 2, "march": 3, "april": 4, "may": 5, "june": 6,
    "july": 7, "august": 8, "september": 9, "october": 10, "november": 11,
    "december": 12, "jan": 1, "feb": 2, "mar": 3, "apr": 4, "jun": 6,
    "jul": 7, "aug": 8, "sep": 9, "oct": 10, "nov": 11, "dec": 12,
}

# "آخر تحديث للصفحة: 02/12/2026" / "Page updated: 02/12/2026" - both use
# DD/MM/YYYY on the live site (checked 2026-12-03).
_PAGE_UPDATED_RE = re.compile(
    r"(?:آخر\s*تحديث\s*للصفحة|Page\s+updated)\s*:?\s*(\d{1,2})/(\d{1,2})/(\d{4})",
    re.I)

# "تمت التجربة في 1 ديسمبر 2026" / "tested 1 December 2026"
_TESTED_AR_RE = re.compile(r"تمت\s*التجربة\s*في\s*(\d{1,2})\s+([^\s،,.]+)\s+(\d{4})")
_TESTED_EN_RE = re.compile(r"tested\s+(?:on\s+)?(\d{1,2})\s+([A-Za-z]+)\s+(\d{4})", re.I)

_CODE_TOKEN_RE = re.compile(r"\b[A-Z0-9][A-Z0-9._-]{2,19}\b")


def _mkdate(y, m, d):
    try:
        return dt.date(int(y), int(m), int(d))
    except (TypeError, ValueError):
        return None


def parse_page_updated(text: str):
    """The page's own 'last updated' date, or None when the page has none."""
    m = _PAGE_UPDATED_RE.search(text or "")
    if not m:
        return None
    d, mo, y = m.group(1), m.group(2), m.group(3)
    return _mkdate(y, mo, d)  # DD/MM/YYYY on the live site


def parse_tested_dates(text: str):
    """Every 'tested on <date>' sentence in the given text, as
    [(code_or_None, date)]. The code is read from the same sentence, which is
    how the proof captions are written on the live site."""
    out = []
    text = text or ""
    for rx in (_TESTED_AR_RE, _TESTED_EN_RE):
        for m in rx.finditer(text):
            day, month, year = m.group(1), m.group(2), m.group(3)
            month_n = _AR_MONTHS.get(month) or _EN_MONTHS.get(month.lower())
            when = _mkdate(year, month_n, day) if month_n else None
            if not when:
                continue
            sentence = text[max(0, m.start() - 200):m.end() + 60]
            tokens = _CODE_TOKEN_RE.findall(sentence)
            out.append((tokens[0] if tokens else None, when))
    return out


def tier_for(proof_date, page_date):
    """(tier, date). A cart-test date always beats the page-level date."""
    if proof_date:
        return "tested", proof_date
    if page_date:
        return "updated", page_date
    return "unverified", None


def age_days(when, today=None):
    if not when:
        return None
    today = today or dt.date.today()
    return (today - when).days

"""Enumerate published codes from the client's own coupon site.

The site publishes no per-code URL (coupon-sitemap.xml is empty on the live
site, 2026-12-03): codes live inside store pages, two rows per language page.
So the unit of collection is the store page, and the unit of checking is
(store, code) with one check row per language page.

Every selector here was read off the live markup, not guessed.
"""
import re
from urllib.parse import unquote, urljoin, urlparse

from selectolax.lexbor import LexborHTMLParser as HTMLParser

from ..crawler.sitemap import parse_sitemap

# The coupon row on a store page: code text, terms drawer, outbound /go/ link.
ROW_SEL = ".cphub-store-coupon-row"
CODE_TEXT_SEL = ".cphub-crow-code-text"
VISIT_SEL = "a.cphub-crow-visit-link, a[href*='/go/']"
TERMS_SEL = ".cphub-crow-terms-drawer"
# Product cards repeat a code beside a product with its own /go/ link.
CARD_CODE_SEL = ".ctk-pcard__code b, .ctk-pcard__code"
PROOF_SEL = ".ctk-proof__item, .ctk-proof figure"

_BOILERPLATE_HINTS = ("تختلف شروط الكود", "قد تتغير", "may vary", "vary by store",
                      "varies by store", "review the checkout page")
_EN_PREFIX = re.compile(r"^/en(?:/|$)", re.I)


def store_sitemap_url(base_url: str, index_xml: str) -> str:
    """The store sitemap advertised by the site's own sitemap index."""
    pages, children = parse_sitemap(index_xml or "")
    for child in children:
        if "store-sitemap" in child:
            return child
    for child in children:
        if "page-sitemap" in child:
            return child
    return urljoin(base_url, "/store-sitemap.xml")


def store_page_urls(sitemap_xml: str) -> list[str]:
    pages, _children = parse_sitemap(sitemap_xml or "")
    out, seen = [], set()
    for u in pages:
        if u not in seen:
            seen.add(u)
            out.append(u)
    return out


def lang_of_url(url: str, base_url: str = "") -> str:
    return "en" if _EN_PREFIX.match(urlparse(url).path or "") else "ar"


def _slug_name(url: str) -> str:
    path = unquote(urlparse(url).path or "").rstrip("/")
    slug = path.rsplit("/", 1)[-1] if path else ""
    return slug.replace("-", " ").strip()


def _attr(node, name):
    if node is None:
        return ""
    return (node.attributes or {}).get(name, "") or ""


def _text(node):
    if node is None:
        return ""
    return (node.text(separator=" ", strip=True) or "").strip()


def terms_state(terms: str, code: str, same_text_count: int) -> str:
    """'none' | 'generic' | 'specific'.

    The live store pages ship one boilerplate paragraph ('تختلف شروط الكود ...
    حسب المتجر') inside every drawer, so a non-empty drawer is NOT evidence
    that this code's terms are described. Generic text must not pass.
    """
    t = (terms or "").strip()
    if not t:
        return "none"
    low = t.lower()
    if any(h.lower() in low for h in _BOILERPLATE_HINTS) and len(t) < 260:
        return "generic"
    if same_text_count > 1:
        return "generic"
    if code and code.upper() in t.upper():
        return "specific"
    if re.search(r"\d", t) and len(t) >= 40:
        return "specific"
    return "specific" if len(t) >= 120 else "generic"


def extract_occurrences(html: str, page_url: str, base_url: str = "") -> dict:
    """{store_name, page_updated_text, occurrences: [...], deal_rows: n}"""
    tree = HTMLParser(html or "")
    lang = lang_of_url(page_url, base_url)
    page_store = _attr(tree.css_first("[data-store]"), "data-store")
    if not page_store:
        page_store = _slug_name(page_url)

    occ, seen = [], set()
    terms_by_code = {}
    deal_rows = 0
    seen_nodes = set()
    for row in tree.css(ROW_SEL):
        if id(row) in seen_nodes:      # overlapping selectors can repeat a node
            continue
        seen_nodes.add(id(row))
        kind = (_attr(row, "data-type") or "code").lower()
        visit = row.css_first(VISIT_SEL)
        code_node = row.css_first(CODE_TEXT_SEL)
        code = _text(code_node) or _attr(visit, "data-code")
        if kind == "deal" or not code:
            deal_rows += 1
            continue
        store = _attr(visit, "data-store") or _text(row.css_first("[data-store]")) or page_store
        terms = _text(row.css_first(TERMS_SEL))
        terms_by_code[code.strip().upper()] = terms
        go_url = _attr(visit, "href") or _attr(visit, "data-redirect-url")
        key = ("row", code.strip().upper())
        if key in seen:
            continue
        seen.add(key)
        occ.append({"code": code.strip(), "kind": "code", "store_name": store,
                    "go_url": urljoin(page_url, go_url) if go_url else "",
                    "terms_text": terms, "source": "row"})

    # Codes published only on a product card (no coupon row above them).
    for card in tree.css(".ctk-pcard"):
        code_node = card.css_first(CARD_CODE_SEL)
        code = _text(code_node)
        if not code or not re.match(r"^[A-Za-z0-9._-]{3,20}$", code):
            continue
        key = ("row", code.upper())
        if key in seen:
            continue
        seen.add(key)
        link = card.css_first("a[href*='/go/'], a.ctk-pcard__btn")
        go_url = _attr(link, "href")
        occ.append({"code": code, "kind": "code", "store_name": page_store,
                    "go_url": urljoin(page_url, go_url) if go_url else "",
                    "terms_text": "", "source": "card"})

    counts = {}
    for t in terms_by_code.values():
        counts[t] = counts.get(t, 0) + 1
    for o in occ:
        o["terms_state"] = terms_state(o["terms_text"], o["code"],
                                       counts.get(o["terms_text"], 0))

    return {"store_name": page_store, "lang": lang,
            "page_updated_text": _page_updated_text(tree),
            "occurrences": occ, "deal_rows": deal_rows}


def _page_updated_text(tree) -> str:
    """Text carrying the page's own last-updated line.

    Scanning the whole body is safe because the date regex is anchored on the
    literal label ("آخر تحديث للصفحة" / "Page updated"), which only the hero
    uses - unlike a bare date, which also appears in proof captions.
    """
    body = tree.body
    if body is None:
        return ""
    return body.text(separator=" ", strip=True) or ""


def proof_dates(html: str) -> dict:
    """{CODE: date} from the cart-screenshot proof captions."""
    from . import evidence
    tree = HTMLParser(html or "")
    out = {}
    for fig in tree.css(PROOF_SEL):
        cap = _text(fig.css_first("figcaption")) or _text(fig)
        for code, when in evidence.parse_tested_dates(cap):
            if code:
                out.setdefault(code.upper(), when)
    return out

"""HTML field extraction (selectolax) + helpers shared by checks."""
import hashlib
import json
import re
from urllib.parse import urljoin, urlparse, urldefrag, unquote
from selectolax.lexbor import LexborHTMLParser as HTMLParser

from app.core import claims as claims_mod, schema_text

# A tag that ended up in the rendered text (broken/unclosed markup).
_LEAKED_TAG_RE = re.compile(r"</?[a-zA-Z][a-zA-Z0-9]{0,12}(\s[^<>]{0,60})?/?>")
_WORD_RE = re.compile(r"\S+")


# --- trust signals (knowledge base R97-R109) -------------------------------
# The trust layer asks four questions of a site: is there an About page, is it
# linked, does the Contact page carry a real way to get in touch, and does an
# article say who wrote it and when. The signals are read once here, at crawl
# time, because raw HTML is never stored.
ABOUT_PATH_RE = re.compile(
    r"(about|about-us|aboutus|company|who-we-are|our-team|team|profile|"
    r"\u0645\u0646-\u0646\u062d\u0646|\u0639\u0646-\u0627\u0644\u0634\u0631\u0643\u0629|"
    r"\u0639\u0646-\u0627\u0644\u0645\u062f\u0648\u0646\u0629|\u0639\u0646-\u0627\u0644\u0645\u0648\u0642\u0639|"
    r"\u0627\u0644\u0634\u0631\u0643\u0629)", re.I)
CONTACT_PATH_RE = re.compile(
    r"(contact|contact-us|contactus|reach-us|support|"
    r"\u0627\u062a\u0635\u0644|\u062a\u0648\u0627\u0635\u0644|\u0627\u0644\u062f\u0639\u0645)", re.I)
# Where a site keeps proof that other people vouch for it (R99: the reputation
# part of the trust layer). Narrow on purpose: a random page that happens to
# contain the word "reviews" is not a reputation page.
REPUTATION_PATH_RE = re.compile(
    r"(reviews?|testimonials?|press|media-kit|in-the-news|newsroom|awards?|"
    r"certificat|accreditation|case-?studies|clients|partners|"
    r"\u0622\u0631\u0627\u0621|\u062a\u0642\u064a\u064a\u0645\u0627\u062a|"
    r"\u0634\u0647\u0627\u062f\u0627\u062a|\u062c\u0648\u0627\u0626\u0632|"
    r"\u0639\u0645\u0644\u0627\u0624\u0646\u0627)", re.I)


def _author_from(node, depth: int = 0):
    """The first author/creator name anywhere in a JSON-LD node."""
    if depth > 4:
        return None
    if isinstance(node, list):
        for item in node:
            found = _author_from(item, depth + 1)
            if found:
                return found
        return None
    if not isinstance(node, dict):
        return None
    for key in ("author", "creator"):
        value = node.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()[:120]
        if isinstance(value, dict):
            name = value.get("name")
            if isinstance(name, str) and name.strip():
                return name.strip()[:120]
        if isinstance(value, list):
            for item in value:
                if isinstance(item, dict) and isinstance(item.get("name"), str) \
                        and item["name"].strip():
                    return item["name"].strip()[:120]
                if isinstance(item, str) and item.strip():
                    return item.strip()[:120]
    for value in node.values():
        if isinstance(value, (dict, list)):
            found = _author_from(value, depth + 1)
            if found:
                return found
    return None


# Affiliate and paid-tracking links, as a page actually carries them (R281).
# Two families: known affiliate/tracking hosts and the query parameters or path
# segments that only exist to attribute a click. Deliberately narrow: a plain
# outbound link is not an affiliate link, and guessing would turn every shop
# link into a finding.
_AFFILIATE_HOST_RE = re.compile(
    r"(^|\.)(awin1\.com|shareasale\.com|impact\.com|prf\.hn|clickbank\.net|"
    r"cj\.com|anrdoezrs\.net|dpbolvw\.net|jdoqocy\.com|kqzyfj\.com|tkqlhce\.com|"
    r"linksynergy\.com|admitad\.com|partnerize\.com|travelpayouts\.com|"
    r"aliexpress\.com|sovrn\.com|viglink\.com|skimresources\.com)$", re.I)
_AFFILIATE_PARAM_RE = re.compile(
    r"[?&](aff|aff_id|affid|affiliate|affiliate_id|partner|partner_id|ref|refid|"
    r"referrer|tag|via|irclickid|clickid|ranMID|ranEAID)=", re.I)
_AFFILIATE_UTM_RE = re.compile(r"[?&]utm_(source|medium)=(affiliate|aff|partner)", re.I)
_AFFILIATE_PATH_RE = re.compile(r"/(go|out|redirect|refer|click|away)(/|\?|$)", re.I)


# First-hand experience markers (R166). Only phrases that say "I did this",
# not opinion words: "ممتاز" is a claim, "جربت" is experience.
_FIRST_PERSON_RE = re.compile(
    r"(\u062c\u0631\u0628\u062a|\u0627\u0633\u062a\u062e\u062f\u0645\u062a|"
    r"\u0642\u0633\u062a|\u0627\u062e\u062a\u0628\u0631\u062a|"
    r"\u0634\u062a\u0631\u064a\u062a|\u0631\u0643\u0628\u062a|"
    r"\u0632\u0631\u062a|\u0639\u0646\u062f\u0646\u0627 \u0641\u064a \u0627\u0644\u0645\u062a\u062c\u0631|"
    r"\bI tested\b|\bwe tested\b|\bI used\b|\bwe used\b|\bI measured\b|"
    r"\bwe measured\b|\bin my experience\b|\bafter \d+ (weeks|months|days)\b)", re.I)


def _experience_signals(tree, text):
    """Signals that the page speaks from first-hand use, and whether a video
    or measured numbers back it up."""
    video = (tree.css_first("video") is not None
             or tree.css_first('iframe[src*="youtube"], iframe[src*="vimeo"], '
                               'iframe[src*="youtu.be"], iframe[src*="dailymotion"]') is not None)
    return {"video": bool(video),
            "stats": bool(re.search(r"\d+([.,]\d+)?\s*(%|\u066a)", text or "")),
            "first_person": bool(_FIRST_PERSON_RE.search(text or ""))}


def _affiliate_signals(links):
    """How many links on the page exist to attribute a click, and which."""
    hits = []
    for link in links or []:
        try:
            parsed = urlparse(link)
        except ValueError:
            continue
        host = (parsed.hostname or "").lower()
        why = None
        if host and _AFFILIATE_HOST_RE.search(host):
            why = "host"
        elif (_AFFILIATE_PARAM_RE.search("?" + (parsed.query or ""))
              or _AFFILIATE_UTM_RE.search("?" + (parsed.query or ""))):
            why = "param"
        elif _AFFILIATE_PATH_RE.search(parsed.path or ""):
            why = "path"
        if why:
            hits.append({"href": link[:200], "why": why})
    return {"count": len(hits), "sample": hits[:5]}


def _trust_signals(tree, links, schema_json):
    """About/Contact links, contact methods, and the author name, if present."""
    about_href = contact_href = None
    for link in links or []:
        path = unquote(urlparse(link).path or "")
        if about_href is None and ABOUT_PATH_RE.search(path):
            about_href = link
        if contact_href is None and CONTACT_PATH_RE.search(path):
            contact_href = link
    methods = []
    if tree.css_first('a[href^="mailto:"]') is not None:
        methods.append("mailto")
    if tree.css_first('a[href^="tel:"]') is not None:
        methods.append("tel")
    for form in tree.css("form"):
        action = (form.attributes.get("action") or "").lower()
        if (form.css_first('input[type="email"]') is not None
                or form.css_first("textarea") is not None
                or "contact" in action):
            methods.append("form")
            break
    author = None
    meta = tree.css_first('meta[name="author"]')
    if meta is not None:
        author = (meta.attributes.get("content") or "").strip()[:120] or None
    if not author:
        author = _author_from([x for x in (schema_json or []) if "__invalid__" not in x])
    if not author:
        node = tree.css_first('[rel="author"], [itemprop="author"], .author, .byline')
        if node is not None:
            author = (node.text(strip=True) or "").strip()[:120] or None
    reputation = []
    for link in links or []:
        path = unquote(urlparse(link).path or "")
        if REPUTATION_PATH_RE.search(path):
            reputation.append(link[:200])
    # Review / rating markup is reputation evidence even without a page.
    schema_reviews = False
    for node in (schema_json or []):
        if isinstance(node, dict) and "__invalid__" not in node:
            blob = json.dumps(node, ensure_ascii=False)
            if ('"aggregateRating"' in blob or '"Review"' in blob
                    or '"review"' in blob or '"AggregateRating"' in blob):
                schema_reviews = True
                break
    return {"about_href": about_href, "contact_href": contact_href,
            "contact_methods": sorted(set(methods)), "author": author,
            "reputation_links": sorted(set(reputation))[:5],
            "schema_reviews": schema_reviews}


def normalize_url(url: str) -> str:
    url, _frag = urldefrag(url)
    return url


def _host_key(netloc: str) -> str:
    """Host without port and without a leading "www." — www is the same site."""
    h = (netloc or "").lower().split(":")[0]
    return h[4:] if h.startswith("www.") else h


def same_host(url: str, base_url: str) -> bool:
    """True when both URLs are on the same site.

    www and the bare domain count as one site: a project saved as
    https://www.example.com must still follow the site's own links and sitemaps
    that point at https://example.com (QA round 9: kwbookstore crawled as a
    single page because every internal link was on the bare domain).
    """
    return _host_key(urlparse(url).netloc) == _host_key(urlparse(base_url).netloc)


# Self-crawl safety (Kareem): never follow auth/admin/logout endpoints. A GET
# on /logout can end a session, /auth/* redirects to third-party OAuth pages
# with huge state URLs, /admin is private. Matches the segment, not substrings
# (/author stays crawlable).
EXCLUDED_PATH_PREFIXES = ("/auth", "/admin", "/logout", "/lang")


def is_excluded_path(url: str) -> bool:
    path = (urlparse(url).path or "/").lower()
    return any(path == p or path.startswith(p + "/")
               for p in EXCLUDED_PATH_PREFIXES)


def _image_context(img, max_chars: int = 200) -> dict:
    """What the page itself says around an image, for an honest alt suggestion.

    The alt fixer used to read only the file name, which says nothing about a
    photo called IMG_2231. The caption, the title attribute, the link the image
    sits in and the nearest block of text are on the page already, so the
    suggestion can come from the page instead of a guess. Nothing here invents
    a description: an image with none of these is left without an alt.
    """
    def clean(node):
        try:
            return " ".join((node.text(separator=" ", strip=True) or "").split())[:max_chars]
        except Exception:  # noqa: BLE001 - one broken node must not fail a crawl
            return ""

    out = {}
    node, depth = img.parent, 0
    while node is not None and depth < 8:
        tag = (getattr(node, "tag", "") or "").lower()
        if tag == "figure" and "caption" not in out:
            cap = node.css_first("figcaption")
            if cap is not None:
                out["caption"] = clean(cap)
        elif tag == "a" and "link" not in out:
            out["link"] = clean(node)
        elif tag in ("p", "li", "figcaption", "div") and "near" not in out:
            out["near"] = clean(node)
        node, depth = node.parent, depth + 1
    title = (img.attributes.get("title") or "").strip()
    if title:
        out["title"] = " ".join(title.split())[:max_chars]
    return {k: v for k, v in out.items() if v}


def _json_error_text(exc) -> str:
    """The JSON parser's own words, with the place: what the owner has to fix.

    A page with no JSON-LD is not an error (schema_valid stays None); a block
    that fails to parse is, and the reason travels to the screen and the API
    as schema_error (عيب 89, 8 December).
    """
    msg = getattr(exc, "msg", None) or str(exc)
    line = getattr(exc, "lineno", None)
    col = getattr(exc, "colno", None)
    if line and col:
        return f"{msg} (line {line}, column {col})"
    return msg


def extract_page(html: str, url: str, base_url: str) -> dict:
    tree = HTMLParser(html)
    # Bypass blocks (R220/R221): a skip link, a main landmark, or a heading is
    # how a keyboard user gets past the repeated navigation. Read here, before
    # the chrome is stripped from the content scope below.
    _skip_re = re.compile(r"(skip|تخطي|تخطَّ|تجاوز|انتقل\s*إلى\s*المحتوى)", re.I)
    _a11y = {
        "skip_link": any(
            (a.attributes.get("href") or "").strip().startswith("#")
            and _skip_re.search((a.text(strip=True) or a.attributes.get("aria-label") or ""))
            for a in tree.css("a[href]")[:8]),
        "main": bool(tree.css_first("main, [role='main']")),
        "nav": bool(tree.css_first("nav, [role='navigation']")),
        "links": len(tree.css("a[href]")),
        # R222/R223: the heading hierarchy is the page's programmatic
        # structure. A jump from h1 to h3 (level +2) is a shape only the eye
        # sees correctly.
        "heading_levels": [int(n.tag[1]) for n in tree.css("h1, h2, h3, h4, h5, h6")[:40]
                           if n.tag and len(n.tag) == 2 and n.tag[1].isdigit()],
    }
    title_node = tree.css_first("title")
    meta_desc = tree.css_first('meta[name="description"]')
    robots_meta = tree.css_first('meta[name="robots"]')
    canonical = tree.css_first('link[rel="canonical"]')
    html_node = tree.css_first("html")
    h1s = [h.text(strip=True) for h in tree.css("h1")]
    links = []
    for a in tree.css("a[href]"):
        href = a.attributes.get("href", "").strip()
        if not href or href.startswith(("javascript:", "mailto:", "tel:")):
            continue
        absu = normalize_url(urljoin(url, href))
        if absu.startswith("http"):
            links.append(absu)

    images_without_alt = 0
    images_missing_alt = []
    for img in tree.css("img"):
        alt = img.attributes.get("alt")
        if alt is None or alt.strip() == "":
            images_without_alt += 1
            src = (img.attributes.get("src") or img.attributes.get("data-src") or "").strip()
            if src:
                item = {"src": normalize_url(urljoin(url, src))}
                item.update(_image_context(img))
                images_missing_alt.append(item)
    schema_json = []
    schema_valid = None      # nothing to judge until a JSON-LD block exists
    schema_error = ""
    for s in tree.css('script[type="application/ld+json"]'):
        raw = s.text() or ""
        try:
            parsed = json.loads(raw)
        except (json.JSONDecodeError, ValueError) as exc:
            schema_valid = False
            if not schema_error:
                schema_error = _json_error_text(exc)
            schema_json.append({"__invalid__": raw[:200]})
            continue
        if not isinstance(parsed, (dict, list)):
            schema_valid = False
            if not schema_error:
                schema_error = "the JSON-LD block is not an object or an array"
            schema_json.append({"__invalid__": raw[:200]})
            continue
        schema_json.append(parsed)
    if schema_json and schema_valid is None:
        schema_valid = True
    hreflangs = []
    for l in tree.css('link[rel="alternate"][hreflang]'):
        hreflangs.append({"hreflang": l.attributes.get("hreflang", ""),
                          "href": urljoin(url, l.attributes.get("href", ""))})
    # Search/social visibility signals (OG/Twitter, viewport, lang/dir,
    # schema types, sameAs, video). Computed BEFORE the chrome-stripping below
    # (it decomposes iframes). Stored in extras["vis"]; checks skip pages
    # crawled before this existed (key absent), never guess.
    def _meta(sel, attr="content"):
        n = tree.css_first(sel)
        return (n.attributes.get(attr, "") or "").strip() if n else ""

    def _types_and_sameas(node, types, same):
        if isinstance(node, list):
            for x in node:
                _types_and_sameas(x, types, same)
        elif isinstance(node, dict):
            t = node.get("@type")
            for tt in (t if isinstance(t, list) else [t]):
                if isinstance(tt, str):
                    types.add(tt)
            sa = node.get("sameAs")
            sa = [sa] if isinstance(sa, str) else (sa if isinstance(sa, list) else [])
            ttypes = {tt for tt in (t if isinstance(t, list) else [t]) if isinstance(tt, str)}
            # sameAs counts only on an Organization/WebSite-type node, https URLs only
            if ttypes & {"Organization", "WebSite", "LocalBusiness", "Corporation"} and \
                    any(isinstance(u, str) and u.strip().lower().startswith("https://") for u in sa):
                same.append(1)
            for v in node.values():
                if isinstance(v, (list, dict)):
                    _types_and_sameas(v, types, same)

    _types, _same = set(), []
    _types_and_sameas([x for x in schema_json if "__invalid__" not in x], _types, _same)
    vis = {
        "og_title": bool(_meta('meta[property="og:title"]')),
        "og_description": bool(_meta('meta[property="og:description"]')),
        "og_image": bool(_meta('meta[property="og:image"]')),
        "og_image_abs": _meta('meta[property="og:image"]').lower().startswith(("http://", "https://")),
        "og_type": _meta('meta[property="og:type"]')[:40],
        "twitter_card": bool(_meta('meta[name="twitter:card"]')),
        "viewport": bool(_meta('meta[name="viewport"]')),
        "html_lang": ((html_node.attributes.get("lang", "") if html_node else "") or "").strip()[:20],
        "html_dir": ((html_node.attributes.get("dir", "") if html_node else "") or "").strip().lower()[:8],
        "schema_types": sorted(_types)[:30],
        "has_sameas": bool(_same),
        "has_video": bool(tree.css_first(
            'video, iframe[src*="youtube.com"], iframe[src*="youtu.be"], iframe[src*="vimeo.com"], iframe[src*="tiktok.com"]')),
        "has_article_meta": bool(_meta('meta[property="article:published_time"]')),
    }
    # Content scope: near-duplicate/citability signals must compare the page
    # BODY, not the shared chrome. Coupon sites ship 60-130KB of identical
    # megamenu/header text; sampling the first ~1200 words of full <body>
    # made every page a "near_duplicate 1.0" of every other (36k false
    # positives on couponatkom, Hossam's review of crawl 19). Prefer
    # main/article; otherwise strip chrome from body.
    # R77 asks whether a VISITOR can see the markup's value, and a visitor sees
    # the byline and the header, not only <main>. The duplicate/citability
    # signals below keep the narrow content scope on purpose; the schema
    # comparison gets the whole page text. couponatkom page 19277 (2026-12-13):
    # datePublished 2026-11-25 sat in the byline above <main> and a healthy page
    # was reported «مخالف».
    _body_node = tree.css_first("body") or tree.root
    page_text = (_body_node.text(separator=" ", strip=True)
                 if _body_node is not None else "")
    # Script and style text is visible to nobody, and the JSON-LD inside it must
    # never count as something the page says.
    for _hidden in tree.css("script, style, noscript, template"):
        _h = _hidden.text()
        if _h:
            page_text = page_text.replace(_h, " ")
    scope = tree.css_first("main, article, [role='main']")
    if scope is None or len(scope.text(strip=True)) < 100:
        for sel in ("nav", "footer", "aside", "form", "select", "button",
                    "script", "style", "noscript", "iframe", "svg"):
            for el in tree.css(sel):
                el.decompose()
        scope = tree.css_first("body")
    text = scope.text(separator=" ", strip=True) if scope else ""
    words = _WORD_RE.findall(text)
    # citability (AEO/GEO) signals
    paras = [p.text(strip=True) for p in scope.css("p")] if scope else []
    paras = [pt for pt in paras if len(pt.split()) >= 3]
    first_paragraph = paras[0] if paras else ""
    all_headings = [h.text(strip=True) for h in (scope.css("h2, h3") if scope else [])]
    headings = [h for h in all_headings if h]
    # ب3: an H2/H3 that renders with no text is a structure hole a reader (and
    # Google) sees as a gap. Counted here because raw HTML is never stored.
    empty_headings = len(all_headings) - len(headings)
    question_headings = sum(1 for h in headings if h.rstrip().endswith(("?", "\u061f")))
    long_paras = sum(1 for pt in paras if len(pt.split()) > 60)
    faq_pairs = []
    pending_q = None
    for el in tree.css("h2, h3, p"):
        tag = el.tag
        txt = el.text(strip=True)
        if not txt:
            continue
        if tag in ("h2", "h3"):
            if pending_q and pending_q[1]:
                faq_pairs.append({"q": pending_q[0], "a": pending_q[1]})
            pending_q = [txt, ""] if txt.rstrip().endswith(("?", "\u061f")) else None
        elif tag == "p" and pending_q is not None and not pending_q[1] and len(txt.split()) >= 8:
            pending_q[1] = txt[:500]
    if pending_q and pending_q[1]:
        faq_pairs.append({"q": pending_q[0], "a": pending_q[1]})
    faq_pairs = faq_pairs[:10]
    # The meta tags as the page declares them (R131/R132): Google ignores the
    # names it does not support, and a googlebot tag overrides robots for
    # Google, so the audit has to see both to say anything about them.
    meta_map: dict[str, str] = {}
    for node in tree.css("meta[name], meta[property]"):
        key = (node.attributes.get("name") or node.attributes.get("property") or "").strip().lower()
        content = (node.attributes.get("content") or "").strip()
        if key and content and key not in meta_map:
            meta_map[key] = content[:200]
    mod_node = tree.css_first('meta[property="article:modified_time"], meta[name="last-modified"]')
    pub_node = tree.css_first('meta[property="article:published_time"], meta[name="date"]')
    time_node = tree.css_first("time[datetime]")
    extras = {
        "meta": dict(list(meta_map.items())[:30]),
        "images_total": len(tree.css("img[src]")),   # R10: images exist at all
        "a11y": _a11y,                               # R220/R221: bypass blocks
        "first_paragraph": first_paragraph[:300],
        # ب3: markup that leaked into visible text means broken/unclosed tags.
        "leaked_tags": len(_LEAKED_TAG_RE.findall(text)) if text else 0,
        "empty_headings": empty_headings,
        "text_tail": text[-160:] if text else "",
        "first_paragraph_words": len(first_paragraph.split()),
        "headings": headings[:30],
        "question_headings": question_headings,
        "para_count": len(paras),
        "long_paras": long_paras,
        "has_blockquote": bool(tree.css_first("blockquote")),
        "has_stats": bool(re.search(r"\d+([.,]\d+)?\s*(%|\u066a)", text)),
        "has_year": bool(re.search(r"\b(19|20)\d{2}\b", text)),
        "has_update_date": bool(tree.css_first(
            'meta[property="article:modified_time"], meta[name="last-modified"], time[datetime]')),
        "date_modified": ((mod_node.attributes.get("content", "") if mod_node else "")
                          or (time_node.attributes.get("datetime", "") if time_node else ""))[:40] or None,
        "date_published": (pub_node.attributes.get("content", "")[:40] if pub_node else "") or None,
        "faq_pairs": faq_pairs,
        "vis": vis,
        "trust": _trust_signals(tree, links, schema_json),
        # R77: does the markup say the same numbers the page says?
        "schema_text": schema_text.compare(schema_json, page_text),
        # R281: does this page exist to send paid clicks?
        "affiliate": _affiliate_signals(links),
        # R166: does the page show it was written from actual use?
        "experience": _experience_signals(tree, text),
        # R235: the sentences a human should check, kept as a list, never judged
        "claims": claims_mod.claims(text),
    }
    mixed = False
    for tag in tree.css("img[src], script[src], link[href], video[src], audio[src], iframe[src]"):
        for attr in ("src", "href"):
            v = tag.attributes.get(attr)
            if v and v.startswith("http://") and url.startswith("https://"):
                mixed = True
    return {
        "title": title_node.text(strip=True) if title_node else None,
        "meta_description": meta_desc.attributes.get("content", "").strip() if meta_desc else None,
        "h1": h1s[0] if h1s else None,
        "h1_count": len(h1s),
        "canonical": urljoin(url, canonical.attributes["href"]) if canonical and canonical.attributes.get("href") else None,
        "robots_meta": robots_meta.attributes.get("content", "").lower() if robots_meta else "",
        "lang": (html_node.attributes.get("lang", "") if html_node else "") or None,
        "word_count": len(words),
        "links": sorted(set(links)),
        "internal_links": sorted({l for l in links if same_host(l, base_url) and not is_excluded_path(l)}),
        "images_without_alt": images_without_alt,
        "images_missing_alt": images_missing_alt[:60],  # alt auto-fix input (bounded)
        "schema_json": schema_json,
        "schema_valid": schema_valid,
        "schema_error": schema_error,
        "extras": dict(extras, images_missing_alt=images_missing_alt[:60]),
        "hreflangs": hreflangs,
        "mixed_content": mixed,
        "text": text,
        "content_hash": hashlib.sha256(re.sub(r"\s+", " ", text).encode()).hexdigest(),
        "shingles": sorted({hashlib.md5(" ".join(words[i:i+5]).encode()).hexdigest()[:12]
                            for i in range(0, min(max(0, len(words) - 4), 1200), 3)}),
    }

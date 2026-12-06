"""AI-crawler readiness (GEO plan, item 2).

Answers one question for a project: can the answer engines actually read
this site? It reads robots.txt the way the crawlers do (RFC 9309: longest
matching rule wins, `*` wildcards, `$` end anchor, groups merged per agent),
checks the AI bots that matter for AEO/GEO, and reports what to change.

Pure except for fetch(); every network call goes through an injected
fetcher, so tests run without a server.
"""
from __future__ import annotations

import re
from urllib.parse import urljoin, urlparse

UA = "ZuhoorAEO/1.0 (+https://seo-agent-yq46.onrender.com)"

# The search crawler itself. Blocking it costs more than a citation: nothing
# from Google Search reaches the page at all, so every other readiness number
# on the screen is meaningless until it is open (knowledge base R02).
SEARCH_BOTS = [
    ("Googlebot", "Google", "فهرسة Google Search، أساس أي ظهور في البحث أو الإجابات"),
]

# Bots that decide whether a brand gets *cited* in an answer. Blocking one of
# these costs visibility; blocking the training bots only costs model memory.
CITATION_BOTS = [
    ("OAI-SearchBot", "OpenAI", "فهرسة نتائج البحث داخل ChatGPT"),
    ("ChatGPT-User", "OpenAI", "زيارة الصفحة لما المستخدم يطلب من ChatGPT"),
    ("ClaudeBot", "Anthropic", "فهرسة Claude لصفحات الويب"),
    ("Claude-User", "Anthropic", "زيارة الصفحة بطلب من مستخدم Claude"),
    ("PerplexityBot", "Perplexity", "فهرسة Perplexity"),
    ("Perplexity-User", "Perplexity", "زيارة الصفحة بطلب من مستخدم Perplexity"),
    ("Google-Extended", "Google", "استخدام المحتوى في Gemini وAI Overviews"),
    ("Applebot-Extended", "Apple", "استخدام المحتوى في Apple Intelligence"),
    ("Bingbot", "Microsoft", "فهرسة Bing، وهي مصدر Copilot"),
    ("DuckAssistBot", "DuckDuckGo", "إجابات DuckDuckGo AI"),
    ("meta-externalagent", "Meta", "فهرسة Meta AI"),
    ("MistralAI-User", "Mistral", "زيارة الصفحة لمستخدمي Le Chat"),
]

TRAINING_BOTS = [
    ("GPTBot", "OpenAI", "تدريب نماذج OpenAI"),
    ("anthropic-ai", "Anthropic", "تدريب نماذج Anthropic"),
    ("CCBot", "Common Crawl", "أرشيف Common Crawl"),
    ("Bytespider", "ByteDance", "تدريب نماذج ByteDance"),
    ("Amazonbot", "Amazon", "فهرسة أمازون"),
    ("cohere-ai", "Cohere", "تدريب نماذج Cohere"),
    ("Diffbot", "Diffbot", "استخراج بيانات"),
    ("ImagesiftBot", "Imagesift", "فهرسة الصور"),
    ("FacebookBot", "Meta", "تدريب Meta"),
    ("YouBot", "You.com", "فهرسة You.com"),
]

ALL_BOTS = [(a, o, w, "search") for a, o, w in SEARCH_BOTS] + \
           [(a, o, w, "citation") for a, o, w in CITATION_BOTS] + \
           [(a, o, w, "training") for a, o, w in TRAINING_BOTS]

_SPACES = re.compile(r"\s+")


# ---------------------------------------------------------------- fetching

def default_fetch(url: str, timeout: float = 15.0) -> dict:
    """GET a URL and return {status, url, headers, text, error}.

    httpx when the app has it (it does), urllib otherwise, so the same code
    runs inside ظهور and in a bare script.
    """
    try:
        import httpx
        with httpx.Client(follow_redirects=True, timeout=timeout,
                          headers={"User-Agent": UA}) as client:
            r = client.get(url)
            ctype = r.headers.get("content-type", "")
            text = r.text if "text" in ctype or "xml" in ctype or "json" in ctype else ""
            return {"status": r.status_code, "url": str(r.url),
                    "headers": dict(r.headers), "text": text, "error": ""}
    except ImportError:
        pass
    except Exception as exc:  # noqa: BLE001 - network layer, message is enough
        return {"status": 0, "url": url, "headers": {}, "text": "",
                "error": f"{type(exc).__name__}: {exc}"}

    import urllib.error
    import urllib.request
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read(3_000_000)
            charset = resp.headers.get_content_charset() or "utf-8"
            return {"status": resp.status, "url": resp.geturl(),
                    "headers": dict(resp.headers),
                    "text": raw.decode(charset, "replace"), "error": ""}
    except urllib.error.HTTPError as exc:
        return {"status": exc.code, "url": url, "headers": dict(exc.headers or {}),
                "text": "", "error": ""}
    except Exception as exc:  # noqa: BLE001
        return {"status": 0, "url": url, "headers": {}, "text": "",
                "error": f"{type(exc).__name__}: {exc}"}


# ------------------------------------------------------------ robots.txt

def parse_robots(text: str) -> list:
    """Parse robots.txt into [(agents, [(allow, path), ...]), ...] groups."""
    groups, agents, rules = [], [], []
    for raw in (text or "").splitlines():
        line = raw.split("#", 1)[0].strip()
        if not line or ":" not in line:
            continue
        field, value = line.split(":", 1)
        field, value = field.strip().lower(), value.strip()
        if field == "user-agent":
            if rules:
                groups.append((agents, rules))
                agents, rules = [], []
            agents.append(value.lower())
        elif field in ("allow", "disallow") and agents:
            rules.append((field == "allow", value))
    if agents:
        groups.append((agents, rules))
    return groups


def rules_for(groups, agent: str) -> tuple:
    """Merged rules for one agent: its own groups plus the `*` groups."""
    agent = agent.lower()
    own, star = [], []
    for agents, rules in groups:
        if agent in agents:
            own.extend(rules)
        elif "*" in agents:
            star.extend(rules)
    return own if own else star, bool(own)


def _match(pattern: str, path: str) -> bool:
    if pattern == "":
        return False
    anchored = pattern.endswith("$")
    if anchored:
        pattern = pattern[:-1]
    regex = "^" + ".*".join(re.escape(part) for part in pattern.split("*"))
    if anchored:
        regex += "$"
    return re.match(regex, path) is not None


def is_allowed(rules, path: str = "/") -> bool:
    """Longest matching rule wins; Allow wins a tie (RFC 9309 §2.2.2)."""
    best_len, allowed = -1, True
    for allow, pattern in rules:
        if _match(pattern, path):
            length = len(pattern.rstrip("$"))
            if length > best_len or (length == best_len and allow):
                best_len, allowed = length, allow
    return allowed


def sitemaps_in_robots(text: str) -> list:
    out = []
    for raw in (text or "").splitlines():
        line = raw.split("#", 1)[0].strip()
        if ":" in line:
            field, value = line.split(":", 1)
            if field.strip().lower() == "sitemap" and value.strip():
                out.append(value.strip())
    return out


def bot_access(robots_text: str, paths: list, bots=None) -> list:
    """Per-bot verdict for the paths we care about."""
    groups = parse_robots(robots_text)
    out = []
    for agent, operator, why, kind in (bots or ALL_BOTS):
        rules, explicit = rules_for(groups, agent)
        blocked = [p for p in paths if not is_allowed(rules, p)]
        if not blocked:
            state = "allowed"
        elif len(blocked) == len(paths):
            state = "blocked"
        else:
            state = "partial"
        out.append({"agent": agent, "operator": operator, "why": why,
                    "kind": kind, "state": state, "explicit": explicit,
                    "blocked_paths": blocked})
    return out


# ------------------------------------------------------------------ llms.txt

def audit_llms(base_url: str, fetch=None) -> dict:
    """Is there an llms.txt, and is it worth anything to an assistant?"""
    fetch = fetch or default_fetch
    url = urljoin(base_url.rstrip("/") + "/", "llms.txt")
    res = fetch(url)
    if res["status"] != 200 or not (res["text"] or "").strip():
        return {"url": url, "status": res["status"], "present": False,
                "bytes": 0, "h1": "", "summary": "", "links": 0,
                "sections": 0, "error": res.get("error", "")}
    text = res["text"]
    h1 = next((ln[2:].strip() for ln in text.splitlines()
               if ln.startswith("# ")), "")
    summary = next((ln[2:].strip() for ln in text.splitlines()
                    if ln.startswith("> ")), "")
    links = len(re.findall(r"^\s*[-*]\s*\[[^\]]+\]\([^)]+\)", text, re.M))
    sections = len(re.findall(r"^## ", text, re.M))
    return {"url": url, "status": res["status"], "present": True,
            "bytes": len(text.encode("utf-8")), "h1": h1, "summary": summary,
            "links": links, "sections": sections, "error": ""}


# ------------------------------------------------------------------- audit

def audit_access(base_url: str, paths=None, fetch=None) -> dict:
    """Everything a crawler hits before it reads a page."""
    fetch = fetch or default_fetch
    base = (base_url or "").strip().rstrip("/")
    if not base:
        return {"base_url": "", "error": "empty base_url"}
    if not base.startswith(("http://", "https://")):
        base = "https://" + base
    home = fetch(base + "/")
    robots_url = urljoin(base + "/", "robots.txt")
    robots = fetch(robots_url)
    robots_text = robots["text"] if robots["status"] == 200 else ""
    host = (urlparse(base).hostname or "").lower()
    paths = [p for p in (paths or ["/"]) if p.startswith("/")]
    if "/" not in paths:
        paths.insert(0, "/")
    sitemaps = sitemaps_in_robots(robots_text)
    if not sitemaps:
        for candidate in ("/sitemap.xml", "/sitemap_index.xml"):
            probe = fetch(urljoin(base + "/", candidate.lstrip("/")))
            if probe["status"] == 200 and "<" in (probe["text"] or "")[:200]:
                sitemaps.append(urljoin(base + "/", candidate.lstrip("/")))
                break
    noindex = False
    robots_meta = re.findall(r'<meta[^>]+name=["\']robots["\'][^>]*>',
                             home["text"] or "", re.I)
    for tag in robots_meta:
        if re.search(r'content=["\'][^"\']*noindex', tag, re.I):
            noindex = True
    return {
        "base_url": base,
        "host": host,
        "home": {"status": home["status"], "url": home["url"],
                 "error": home.get("error", "")},
        "robots": {"url": robots_url, "status": robots["status"],
                   "bytes": len(robots_text.encode("utf-8")),
                   "sitemaps": sitemaps,
                   "blanket_block": _blanket_block(robots_text)},
        "home_noindex": noindex,
        "paths_checked": paths,
        "bots": bot_access(robots_text, paths),
        "llms": audit_llms(base, fetch=fetch),
    }


def _blanket_block(robots_text: str) -> bool:
    """`User-agent: *` + `Disallow: /` with no exception for anyone."""
    groups = parse_robots(robots_text)
    star = [rules for agents, rules in groups if agents == ["*"]]
    if not star:
        return False
    rules = star[0]
    return not is_allowed(rules, "/") and not any(a for a, _ in rules)


def _s(value: str) -> str:
    return _SPACES.sub(" ", (value or "")).strip()

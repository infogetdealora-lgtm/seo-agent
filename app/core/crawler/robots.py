"""robots.txt fetch + evaluation (respect robots.txt in all crawling)."""
from urllib.parse import urlparse
from urllib.robotparser import RobotFileParser


def robots_url(base_url: str) -> str:
    p = urlparse(base_url)
    return f"{p.scheme}://{p.netloc}/robots.txt"


def parse_robots(text: str, base_url: str) -> RobotFileParser:
    rp = RobotFileParser()
    rp.set_url(robots_url(base_url))
    rp.parse(text.splitlines())
    return rp


def sitemaps_from_robots(text: str, base_url: str) -> list[str]:
    found = [line.split(":", 1)[1].strip() for line in text.splitlines()
             if line.lower().startswith("sitemap:") and ":" in line]
    if not found:
        p = urlparse(base_url)
        found = [f"{p.scheme}://{p.netloc}/sitemap.xml"]
    return found


# RFC 9309 §2.3.1.4 ("Unreachable status"): a 2xx robots.txt supplies the rules,
# a 4xx (other than 429) means "unavailable" and the crawler may access the site,
# and a 5xx / 429 / network error means "unreachable" and the crawler MUST assume
# complete disallow. The old code folded every non-200 into "missing", so a 500
# or a timeout was reported as "no robots.txt" while the crawl kept going.
DISALLOW_ALL = "User-agent: *\nDisallow: /\n"


def classify_robots_status(status) -> str:
    """available | unavailable | unreachable, per RFC 9309 §2.3.1.4."""
    if status is None:            # network error, timeout, unsafe URL
        return "unreachable"
    if 200 <= status < 300:
        return "available"
    if status == 429 or status >= 500:
        return "unreachable"
    if 400 <= status < 500:
        return "unavailable"
    return "unreachable"          # 1xx/3xx that survived the fetch: cannot tell


def robots_policy(status, text: str, base_url: str):
    """Return (parser, kind) applying the RFC 9309 rules for the given status."""
    kind = classify_robots_status(status)
    if kind == "available":
        return parse_robots(text or "", base_url), kind
    if kind == "unavailable":
        return parse_robots("", base_url), kind
    return parse_robots(DISALLOW_ALL, base_url), kind

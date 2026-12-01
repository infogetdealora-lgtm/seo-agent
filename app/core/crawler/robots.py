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

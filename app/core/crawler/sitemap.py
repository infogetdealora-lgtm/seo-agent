"""Sitemap + sitemap-index parsing."""
import xml.etree.ElementTree as ET

NS = "{http://www.sitemaps.org/schemas/sitemap/0.9}"


def parse_sitemap(xml_text: str) -> tuple[list[str], list[str]]:
    """Returns (page_urls, child_sitemap_urls)."""
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError:
        return [], []
    pages, children = [], []
    tag = root.tag.replace(NS, "")
    if tag == "urlset":
        for u in root.findall(f"{NS}url"):
            loc = u.find(f"{NS}loc")
            if loc is not None and loc.text:
                pages.append(loc.text.strip())
    elif tag == "sitemapindex":
        for s in root.findall(f"{NS}sitemap"):
            loc = s.find(f"{NS}loc")
            if loc is not None and loc.text:
                children.append(loc.text.strip())
    return pages, children

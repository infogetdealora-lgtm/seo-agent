"""Platform auto-detection hints."""
import re
import httpx


def detect_platform(base_url: str, client: httpx.Client | None = None,
                    homepage_html: str | None = None) -> str:
    """wordpress via /wp-json/, salla/zid/shopify via page signatures; else generic."""
    own = client is None
    client = client or httpx.Client(timeout=15)
    try:
        try:
            r = client.get(base_url.rstrip("/") + "/wp-json/",
                           headers={"User-Agent": "SEOAgentBot/0.1"})
            if r.status_code == 200 and "namespaces" in r.text[:5000]:
                return "wordpress"
        except httpx.HTTPError:
            pass
        html = homepage_html
        if html is None:
            try:
                html = client.get(base_url, headers={"User-Agent": "SEOAgentBot/0.1"}).text
            except httpx.HTTPError:
                html = ""
        low = html.lower()
        if re.search(r"salla\.|cdn\.salla\.sa|salla\.sa", low):
            return "salla"
        if re.search(r"zid\.sa|zidstore|cdn\.zid\.sa", low):
            return "zid"
        if "myshopify.com" in low or "cdn.shopify.com" in low or "shopify.theme" in low:
            return "shopify"
        # markup signatures only: the bare word also appears in plain text
        # (e.g. a page that merely lists "WooCommerce" among supported platforms)
        if re.search(r"wp-content/plugins/woocommerce|class=[\"'][^\"']*\bwoocommerce\b|woocommerce_params|wc-block", low):
            return "woocommerce"
        return "generic"
    finally:
        if own:
            client.close()

"""Shared SSRF guard (Kareem's deploy blocker, 2026-12-02).

One safe_url() used everywhere the server fetches a user-influenced URL:
project create/edit, the crawler's fetch() on EVERY redirect hop, and
linkprobe on every hop. Rejects non-http(s) schemes, local hostnames, and
any host resolving to a private/loopback/link-local/multicast/reserved/
unspecified address. DNS is resolved immediately before the connect, which
shrinks (but cannot eliminate) the DNS-rebinding window; the resolution is
re-done after every redirect because the new host is a fresh decision.
"""
import ipaddress
import socket
from urllib.parse import urlparse

# DNS resolution MUST be bounded: getaddrinfo has no timeout of its own, and
# a hanging resolver used to freeze a crawl worker inside pool.map forever
# (run 5 stall, 2026-12-02). On timeout we fail closed (unsafe/unverified),
# never a 404 verdict.
DNS_TIMEOUT_S = 5.0

# py<3.11 raises concurrent.futures.TimeoutError, 3.11+ raises the builtin
from concurrent.futures import ThreadPoolExecutor, TimeoutError as _FutureTimeoutError
_DNS_ERRORS = (socket.gaierror, UnicodeError, OSError, TimeoutError,
               _FutureTimeoutError)


def _getaddrinfo(host, port):
    return socket.getaddrinfo(host, port, proto=socket.IPPROTO_TCP)


# Kareem note 2: ONE shared bounded pool instead of a per-call executor, so a
# hung resolution occupies at most one of 8 threads instead of leaking a
# fresh thread per call. (No result cache: the SSRF guard deliberately
# re-resolves right before each connect.)
_DNS_POOL = ThreadPoolExecutor(max_workers=8, thread_name_prefix="netguard-dns")


def _resolve(host, port):
    return _DNS_POOL.submit(_getaddrinfo, host, port).result(timeout=DNS_TIMEOUT_S)


_NAT64 = ipaddress.ip_network("64:ff9b::/96")


def url_check(url: str) -> str | None:
    """None when safe; else why not: 'invalid' (not an http(s) URL / local name),
    'unresolved' (DNS does not resolve) or 'blocked' (non-public address)."""
    try:
        p = urlparse(url or "")
    except ValueError:
        return "invalid"
    if p.scheme not in ("http", "https") or not p.hostname:
        return "invalid"
    host = p.hostname.lower()
    if host in ("localhost",) or host.endswith((".local", ".internal")):
        return "blocked"
    try:
        infos = _resolve(host, p.port or (443 if p.scheme == "https" else 80))
    except _DNS_ERRORS:
        return "unresolved"
    if not infos:
        return "unresolved"
    for info in infos:
        try:
            ip = ipaddress.ip_address(info[4][0])
        except ValueError:
            return "blocked"
        if isinstance(ip, ipaddress.IPv6Address):
            if ip.ipv4_mapped is not None:
                ip = ip.ipv4_mapped  # judge the embedded IPv4 address
            elif ip in _NAT64:
                return "blocked"
        if ip.is_private or ip.is_loopback or ip.is_link_local \
                or ip.is_multicast or ip.is_reserved or ip.is_unspecified \
                or not ip.is_global:  # also covers CGNAT 100.64.0.0/10
            return "blocked"
    return None


def safe_url(url: str) -> bool:
    """True only for http(s) URLs whose host resolves exclusively to
    public routable addresses."""
    return url_check(url) is None

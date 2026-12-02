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


def safe_url(url: str) -> bool:
    """True only for http(s) URLs whose host resolves exclusively to
    public routable addresses."""
    try:
        p = urlparse(url or "")
    except ValueError:
        return False
    if p.scheme not in ("http", "https") or not p.hostname:
        return False
    host = p.hostname.lower()
    if host in ("localhost",) or host.endswith((".local", ".internal")):
        return False
    try:
        infos = socket.getaddrinfo(host, p.port or (443 if p.scheme == "https" else 80),
                                   proto=socket.IPPROTO_TCP)
    except (socket.gaierror, UnicodeError, OSError):
        return False
    if not infos:
        return False
    for info in infos:
        try:
            ip = ipaddress.ip_address(info[4][0])
        except ValueError:
            return False
        if ip.is_private or ip.is_loopback or ip.is_link_local \
                or ip.is_multicast or ip.is_reserved or ip.is_unspecified:
            return False
    return True

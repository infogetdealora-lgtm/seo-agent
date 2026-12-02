import sys, socket
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app.core.netguard import safe_url


def fake_getaddrinfo(ip):
    def _gai(host, port, proto=socket.IPPROTO_TCP):
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, port))]
    return _gai


def test_rejects_local_and_private(monkeypatch):
    for url, ip in [("http://localhost/x", "127.0.0.1"),
                    ("http://127.0.0.1/x", "127.0.0.1"),
                    ("http://192.168.1.5/", "192.168.1.5"),
                    ("http://10.0.0.9/", "10.0.0.9"),
                    ("http://169.254.169.254/latest/meta-data", "169.254.169.254"),
                    ("http://[::1]/", "::1"),
                    ("http://foo.internal/", "10.1.1.1")]:
        monkeypatch.setattr(socket, "getaddrinfo", fake_getaddrinfo(ip))
        assert not safe_url(url), url


def test_accepts_public(monkeypatch):
    monkeypatch.setattr(socket, "getaddrinfo", fake_getaddrinfo("93.184.216.34"))
    assert safe_url("https://example.com/page")
    assert safe_url("http://example.com:8080/x")


def test_rejects_bad_scheme_and_empty(monkeypatch):
    monkeypatch.setattr(socket, "getaddrinfo", fake_getaddrinfo("93.184.216.34"))
    assert not safe_url("ftp://example.com/")
    assert not safe_url("file:///etc/passwd")
    assert not safe_url("")
    assert not safe_url("javascript:alert(1)")


def test_dns_failure_rejected(monkeypatch):
    def boom(host, port, proto=socket.IPPROTO_TCP):
        raise socket.gaierror("no such host")
    monkeypatch.setattr(socket, "getaddrinfo", boom)
    assert not safe_url("https://nonexistent.invalid/")


def test_fetch_blocks_unsafe_url(monkeypatch):
    """The crawler's fetch() refuses a private-resolving host before any request."""
    import httpx
    from app.core.crawler.fetch import fetch
    monkeypatch.setattr(socket, "getaddrinfo", fake_getaddrinfo("192.168.0.1"))
    with httpx.Client() as client:
        r = fetch(client, "http://internal.example/", rps=0)
    assert r["error"] == "unsafe_url" and r["status"] is None


def test_fetch_blocks_redirect_to_private(monkeypatch):
    """A redirect hop to a private address aborts the chain (SSRF via redirect)."""
    import httpx
    from app.core.crawler.fetch import fetch
    pub = fake_getaddrinfo("93.184.216.34")
    monkeypatch.setattr(socket, "getaddrinfo", pub)

    def handler(request):
        return httpx.Response(301, headers={"location": "http://192.168.0.1/"})

    # second hop resolves private: make getaddrinfo per-host
    def gai(host, port, proto=socket.IPPROTO_TCP):
        ip = "192.168.0.1" if host == "192.168.0.1" else "93.184.216.34"
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, port))]
    monkeypatch.setattr(socket, "getaddrinfo", gai)
    transport = httpx.MockTransport(handler)
    with httpx.Client(transport=transport) as client:
        r = fetch(client, "http://example.com/start", rps=0)
    assert r["error"] == "unsafe_url"

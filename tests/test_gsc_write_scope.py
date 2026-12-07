from app.core.gsc import google as g


def test_read_scope_is_the_default():
    url = g.auth_url("https://x/cb", "st")
    assert "webmasters.readonly" in url
    assert "auth/webmasters+" not in url.replace("readonly", "")


def test_write_scope_only_when_asked():
    url = g.auth_url("https://x/cb", "st", write=True)
    assert "auth/webmasters+" in url or "auth%2Fwebmasters+" in url or "%2Fwebmasters+" in url


def test_has_write_reads_the_stored_grant():
    assert g.has_write("https://www.googleapis.com/auth/webmasters openid email") is True
    assert g.has_write("https://www.googleapis.com/auth/webmasters.readonly openid email") is False
    assert g.has_write("") is False
    assert g.has_write(None) is False

"""Validation calls for webmaster service credentials (Bing, Yandex).
Google uses OAuth (app/core/gsc); these two are key/token based."""
import httpx


def test_bing_api_key(api_key: str) -> tuple[bool, str]:
    try:
        r = httpx.get("https://ssl.bing.com/webmaster/api.svc/json/GetUserSites",
                      params={"apikey": api_key}, timeout=20)
        if r.status_code == 200:
            return True, ""
        return False, f"HTTP {r.status_code}"
    except Exception as e:
        return False, str(e)


def test_yandex_token(token: str) -> tuple[bool, str]:
    try:
        r = httpx.get("https://api.webmaster.yandex.net/v4/user/",
                      headers={"Authorization": f"OAuth {token}"}, timeout=20)
        if r.status_code == 200:
            return True, ""
        return False, f"HTTP {r.status_code}"
    except Exception as e:
        return False, str(e)

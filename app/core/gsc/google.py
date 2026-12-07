"""Google OAuth + Search Console API client (pure httpx, read-only scopes).

Tokens live in the Connection row (type="gsc"), Fernet-encrypted JSON:
{refresh_token, access_token, expires_at, property, scopes}."""
import datetime as dt
import json
import httpx
from app.config import get_settings
from app.core.crypto import encrypt_secret, decrypt_secret

AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
SITES_URL = "https://www.googleapis.com/webmasters/v3/sites"
SEARCH_ANALYTICS_URL = "https://www.googleapis.com/webmasters/v3/sites/{site}/searchAnalytics/query"
SCOPE = "https://www.googleapis.com/auth/webmasters.readonly"
# item 11: the write scope is only asked for when the user opts in from the
# connections page; auto-fix (sitemap submit, re-index requests) needs it.
WRITE_SCOPE = "https://www.googleapis.com/auth/webmasters"
# identity only, so the connections page can name the Google account the
# sync reads from (an empty dashboard is usually the wrong account/property).
IDENTITY_SCOPE = "openid email"
USERINFO_URL = "https://openidconnect.googleapis.com/v1/userinfo"


def configured() -> bool:
    s = get_settings()
    return bool(s.google_client_id and s.google_client_secret)


def has_write(scopes: str | None) -> bool:
    """True when the stored grant carries the Search Console write scope."""
    return bool(scopes) and WRITE_SCOPE in str(scopes).split()


def auth_url(redirect_uri: str, state: str, write: bool = False) -> str:
    s = get_settings()
    q = {
        "client_id": s.google_client_id,
        "redirect_uri": redirect_uri,
        "response_type": "code",
        "scope": f"{WRITE_SCOPE if write else SCOPE} {IDENTITY_SCOPE}",
        "access_type": "offline",
        "prompt": "consent",
        "state": state,
    }
    from urllib.parse import urlencode
    return f"{AUTH_URL}?{urlencode(q)}"


def exchange_code(code: str, redirect_uri: str) -> dict:
    s = get_settings()
    r = httpx.post(TOKEN_URL, data={
        "code": code,
        "client_id": s.google_client_id,
        "client_secret": s.google_client_secret,
        "redirect_uri": redirect_uri,
        "grant_type": "authorization_code",
    }, timeout=30)
    r.raise_for_status()
    return r.json()


def refresh_access_token(refresh_token: str) -> dict:
    s = get_settings()
    r = httpx.post(TOKEN_URL, data={
        "refresh_token": refresh_token,
        "client_id": s.google_client_id,
        "client_secret": s.google_client_secret,
        "grant_type": "refresh_token",
    }, timeout=30)
    r.raise_for_status()
    return r.json()


def account_email(access_token: str) -> str:
    """Best effort: the Google account email behind a token ("" if unknown)."""
    try:
        r = httpx.get(USERINFO_URL, headers={"Authorization": f"Bearer {access_token}"},
                      timeout=15)
        r.raise_for_status()
        return (r.json().get("email") or "")[:200]
    except Exception:  # noqa: BLE001 - identity is a nicety, never fatal
        return ""


def creds_to_encrypted(token_payload: dict, property_url: str = "") -> str:
    data = {
        "refresh_token": token_payload.get("refresh_token", ""),
        "access_token": token_payload.get("access_token", ""),
        "expires_at": (dt.datetime.now(dt.timezone.utc)
                       + dt.timedelta(seconds=int(token_payload.get("expires_in", 3600)))).isoformat(),
        "property": property_url,
        "email": token_payload.get("email", ""),
        "scopes": token_payload.get("scope", SCOPE),
    }
    return encrypt_secret(json.dumps(data))


def read_creds(encrypted: str) -> dict:
    return json.loads(decrypt_secret(encrypted) or "{}")


def valid_access_token(conn) -> str:
    """Return a usable access token, refreshing and persisting when expired."""
    creds = read_creds(conn.encrypted_credentials)
    exp = dt.datetime.fromisoformat(creds.get("expires_at", "2000-01-01T00:00:00+00:00"))
    now = dt.datetime.now(dt.timezone.utc)
    if creds.get("access_token") and exp > now + dt.timedelta(minutes=2):
        return creds["access_token"]
    fresh = refresh_access_token(creds["refresh_token"])
    creds["access_token"] = fresh["access_token"]
    creds["expires_at"] = (now + dt.timedelta(seconds=int(fresh.get("expires_in", 3600)))).isoformat()
    conn.encrypted_credentials = encrypt_secret(json.dumps(creds))
    return creds["access_token"]


def list_sites(access_token: str) -> list[str]:
    r = httpx.get(SITES_URL, headers={"Authorization": f"Bearer {access_token}"}, timeout=30)
    r.raise_for_status()
    return [e["siteUrl"] for e in r.json().get("siteEntry", [])]


SITEMAPS_URL = "https://www.googleapis.com/webmasters/v3/sites/{site}/sitemaps"


def list_sitemaps(access_token: str, site_url: str) -> list[dict]:
    """The sitemaps Search Console has for this property.

    Needs the write scope as well as the read one, so a read-only grant raises
    instead of pretending the property has no sitemaps.
    """
    from urllib.parse import quote
    url = SITEMAPS_URL.format(site=quote(site_url, safe=""))
    r = httpx.get(url, headers={"Authorization": f"Bearer {access_token}"}, timeout=30)
    r.raise_for_status()
    return r.json().get("sitemap") or []


def submit_sitemap(access_token: str, site_url: str, sitemap_url: str) -> dict:
    """Submit (or re-submit) a sitemap. Returns the API's own status code."""
    from urllib.parse import quote
    url = SITEMAPS_URL.format(site=quote(site_url, safe="")) + "/" + quote(sitemap_url, safe="")
    r = httpx.put(url, headers={"Authorization": f"Bearer {access_token}"}, timeout=30)
    if r.status_code >= 400:
        raise httpx.HTTPStatusError(f"submit sitemap http {r.status_code}",
                                    request=r.request, response=r)
    return {"ok": True, "status": r.status_code}


def query_analytics(access_token: str, site_url: str, start: str, end: str,
                    dimensions: list[str], row_limit: int = 25000,
                    start_row: int = 0) -> list[dict]:
    from urllib.parse import quote
    url = SEARCH_ANALYTICS_URL.format(site=quote(site_url, safe=""))
    body = {
        "startDate": start, "endDate": end,
        "dimensions": dimensions,
        "rowLimit": row_limit, "startRow": start_row,
    }
    r = httpx.post(url, json=body,
                   headers={"Authorization": f"Bearer {access_token}"}, timeout=60)
    r.raise_for_status()
    return r.json().get("rows", [])

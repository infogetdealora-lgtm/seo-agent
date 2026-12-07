"""Google Analytics 4 read-only OAuth.

The minimum that makes a connection possible: authorize with
analytics.readonly, store the tokens encrypted, and name the Google account
behind the grant so the connections screen can show what is connected.
Reports and property selection come later; nothing here reads GA4 data yet.
"""
import datetime as dt
import json
from urllib.parse import urlencode

import httpx

from app.config import get_settings
from app.core.crypto import decrypt_secret, encrypt_secret

AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
USERINFO_URL = "https://openidconnect.googleapis.com/v1/userinfo"
SCOPE = "https://www.googleapis.com/auth/analytics.readonly"
IDENTITY_SCOPE = "openid email"


def configured() -> bool:
    s = get_settings()
    return bool(s.google_client_id and s.google_client_secret)


def auth_url(redirect_uri: str, state: str) -> str:
    s = get_settings()
    q = {
        "client_id": s.google_client_id,
        "redirect_uri": redirect_uri,
        "response_type": "code",
        "scope": f"{SCOPE} {IDENTITY_SCOPE}",
        "access_type": "offline",
        "prompt": "consent",
        "state": state,
    }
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
    """Best effort: the Google account behind the grant ("" when unknown)."""
    try:
        r = httpx.get(USERINFO_URL, headers={"Authorization": f"Bearer {access_token}"},
                      timeout=15)
        r.raise_for_status()
        return (r.json().get("email") or "")[:200]
    except Exception:  # noqa: BLE001 - identity is a nicety, never fatal
        return ""


def creds_to_encrypted(token_payload: dict) -> str:
    data = {
        "refresh_token": token_payload.get("refresh_token", ""),
        "access_token": token_payload.get("access_token", ""),
        "expires_at": (dt.datetime.now(dt.timezone.utc)
                       + dt.timedelta(seconds=int(token_payload.get("expires_in", 3600)))).isoformat(),
        "email": token_payload.get("email", ""),
        "scopes": token_payload.get("scope", SCOPE),
    }
    return encrypt_secret(json.dumps(data))


def read_creds(encrypted: str) -> dict:
    return json.loads(decrypt_secret(encrypted) or "{}")

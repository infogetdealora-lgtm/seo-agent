"""CSRF protection for admin writes.

A signed token binds the request to the signed-in account and travels in two
places at once: a SameSite=Lax cookie and a hidden form field (or the
X-CSRF-Token header for non-form callers). A POST is accepted only when both
are present, equal, and signed for the account making the request, so a form
rendered on another site cannot be replayed against the panel.
"""
import hmac

from itsdangerous import BadSignature, URLSafeSerializer

from app.config import get_settings

COOKIE = "sa_csrf"
FIELD = "csrf_token"
HEADER = "x-csrf-token"
MAX_AGE = 7 * 86400


def _ser() -> URLSafeSerializer:
    return URLSafeSerializer(get_settings().secret_key, salt="sa-csrf")


def _norm(email: str | None) -> str:
    return (email or "").strip().lower()


def token_for(email: str) -> str:
    return _ser().dumps({"u": _norm(email)})


def set_cookie(response, email: str) -> str:
    """Attach the account's token to a response (idempotent: same value)."""
    token = token_for(email)
    response.set_cookie(COOKIE, token, httponly=True, samesite="lax",
                        max_age=MAX_AGE)
    return token


def submitted(request, form_token: str = "") -> str:
    return (form_token or request.headers.get(HEADER, "") or "").strip()


def ok(request, email: str, form_token: str = "") -> bool:
    """True only when cookie and submitted token agree and match this account."""
    cookie = (request.cookies.get(COOKIE) or "").strip()
    sent = submitted(request, form_token)
    if not cookie or not sent:
        return False
    if not hmac.compare_digest(cookie, sent):
        return False
    try:
        data = _ser().loads(sent)
    except BadSignature:
        return False
    return _norm(data.get("u")) == _norm(email)

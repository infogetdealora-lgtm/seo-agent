"""CSRF protection (parent, 2026-12-05: the app had none anywhere).

Token = HMAC(secret_key, "csrf:" + <the signed session cookie>) — stateless,
so no server-side session store is needed, and it rotates the moment the user
logs in or out. A browser with no session yet gets a random `sa_csrf` cookie
from the middleware and the token binds to that instead, so the login and
signup forms are covered too.

Enforcement is per path prefix so the rollout can be staged: /admin/* and
/projects/* first (as instructed), the rest after those are proven.
"""
import hashlib
import hmac
import re
import secrets

from app.config import get_settings

COOKIE = "sa_csrf"
FIELD = "csrf_token"
HEADER = "x-csrf-token"
SESSION_COOKIE = "sa_session"

# Stage 1 (parent, 2026-12-05). Widen this list once the forms outside it are
# all carrying the field.
PROTECTED_PREFIXES = ("/admin", "/projects", "/chat")
UNSAFE_METHODS = ("POST", "PUT", "PATCH", "DELETE")

_FIELD_RE = re.compile(rb'name="csrf_token"\r\n\r\n([^\r\n]+)')


def token_from_source(src: str) -> str:
    if not src:
        return ""
    key = get_settings().secret_key.encode()
    return hmac.new(key, b"csrf:" + src.encode(), hashlib.sha256).hexdigest()[:40]


def source_for(request) -> str:
    return (request.cookies.get(SESSION_COOKIE)
            or request.cookies.get(COOKIE)
            or "")


def token_for_email(email: str) -> str:
    """Token bound to the account instead of the cookie (same secret, so it is
    just as unforgeable). Used where only the account is at hand — the admin
    panel's per-route checks and the tests that drive them."""
    return token_from_source("email:" + (email or "").strip().lower())


def token_for(request_or_email) -> str:
    if isinstance(request_or_email, str):
        return token_for_email(request_or_email)
    return token_from_source(source_for(request_or_email))


def field_html(request):
    """Jinja global: the hidden input every POST form carries. Markup, or the
    autoescaper renders it as visible text and the form posts no token."""
    from markupsafe import Markup
    return Markup(f'<input type="hidden" name="{FIELD}" value="{token_for(request)}">')


def verify(request, supplied: str | None) -> bool:
    if not supplied:
        return False
    expected = token_for(request)
    if expected and hmac.compare_digest(expected, supplied):
        return True
    # A token minted for the signed-in account is accepted too: the same HMAC
    # under the server secret, so it cannot be forged from outside.
    # The account-bound variant is accepted only together with its cookie
    # (double submit, as the admin panel expects).
    from app.web import auth
    email = auth.current_user(request)
    cookie = (request.cookies.get(COOKIE) or "")
    if email and hmac.compare_digest(token_for_email(email), supplied) \
            and hmac.compare_digest(cookie, supplied):
        return True
    return False


def is_protected(path: str) -> bool:
    return any(path == p or path.startswith(p + "/") for p in PROTECTED_PREFIXES)


def token_from_body(body: bytes, content_type: str = "") -> str:
    """Pull the token out of a urlencoded or multipart body (the middleware
    reads the body before the route does, so it has to find it itself)."""
    if not body:
        return ""
    if "multipart/form-data" in content_type:
        m = _FIELD_RE.search(body)
        return m.group(1).decode("latin-1") if m else ""
    from urllib.parse import parse_qs
    try:
        vals = parse_qs(body.decode("latin-1"), keep_blank_values=True).get(FIELD)
    except Exception:
        return ""
    return vals[0] if vals else ""


def new_cookie_value() -> str:
    return secrets.token_urlsafe(24)


# --- compatibility with the admin dashboard's own checks (Nader) -----------
# routes_admin.py verifies each admin POST itself. The middleware above
# already refuses a bad token for /admin/*; these keep that module's
# defence-in-depth check working against the same session-bound token.
def submitted(request, form_token: str = "") -> str:
    return (form_token or request.headers.get(HEADER, "") or "").strip()


def ok(request, email: str = "", form_token: str = "") -> bool:
    return verify(request, submitted(request, form_token))


def set_cookie(response, email: str = "") -> str:
    """Attach the account's token as the csrf cookie (idempotent: the same
    value for the same account) so admin pages carry what their forms need."""
    token = token_for_email(email)
    response.set_cookie(COOKIE, token, httponly=True, samesite="lax",
                        max_age=7 * 86400)
    return token

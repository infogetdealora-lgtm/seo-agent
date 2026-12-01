"""Single admin user (v1). Session cookie signed with SECRET_KEY."""
from fastapi import Request, Response
from itsdangerous import URLSafeSerializer, BadSignature
from app.config import get_settings


def _signer() -> URLSafeSerializer:
    return URLSafeSerializer(get_settings().secret_key, salt="seo-agent-auth")


def login(response: Response, email: str):
    response.set_cookie("sa_session", _signer().dumps({"u": email}),
                        httponly=True, samesite="lax", max_age=7 * 86400)


def logout(response: Response):
    response.delete_cookie("sa_session")


def current_user(request: Request) -> str | None:
    raw = request.cookies.get("sa_session")
    if not raw:
        return None
    try:
        return _signer().loads(raw).get("u")
    except BadSignature:
        return None


def check_credentials(email: str, password: str) -> bool:
    s = get_settings()
    return email == s.admin_email and password == s.admin_password

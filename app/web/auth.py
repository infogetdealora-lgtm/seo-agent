"""Multi-user accounts. Session cookie signed with SECRET_KEY; passwords
hashed with PBKDF2-HMAC-SHA256 (stdlib). Admin is seeded from env."""
import hashlib
import hmac
import os
import secrets
from fastapi import Request, Response
from itsdangerous import URLSafeSerializer, BadSignature
from sqlalchemy.orm import Session
from app.config import get_settings
from app.db.models import User

_PBKDF2_ROUNDS = 120_000


def _signer() -> URLSafeSerializer:
    return URLSafeSerializer(get_settings().secret_key, salt="seo-agent-auth")


def hash_password(password: str) -> str:
    salt = os.urandom(16).hex()
    dk = hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt),
                             _PBKDF2_ROUNDS)
    return f"pbkdf2${_PBKDF2_ROUNDS}${salt}${dk.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        _, rounds, salt, hexhash = stored.split("$")
        dk = hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt),
                                 int(rounds))
        return hmac.compare_digest(dk.hex(), hexhash)
    except (ValueError, AttributeError):
        return False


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


def current_user_obj(request: Request, db: Session) -> User | None:
    email = current_user(request)
    if not email:
        return None
    user = db.query(User).filter_by(email=email).first()
    if not user or not user.is_active:
        return None
    return user


def check_credentials(db: Session, email: str, password: str) -> User | None:
    user = db.query(User).filter_by(email=email).first()
    if not user or not user.is_active:
        return None
    if not verify_password(password, user.password_hash):
        return None
    return user


def create_user(db: Session, email: str, password: str,
                is_admin: bool = False) -> User:
    user = User(email=email.strip().lower(), password_hash=hash_password(password),
                is_admin=is_admin, email_confirmed=is_admin,
                confirm_token=None if is_admin else secrets.token_urlsafe(24))
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


def seed_admin(db: Session) -> User:
    """Create the env-configured admin on first run; adopt orphaned rows."""
    from app.db.models import Project
    s = get_settings()
    email = s.admin_email.strip().lower()
    admin = db.query(User).filter_by(email=email).first()
    if not admin:
        admin = User(email=email, password_hash=hash_password(s.admin_password),
                     is_admin=True, email_confirmed=True)
        db.add(admin)
        db.commit()
        db.refresh(admin)
    elif not admin.is_admin:
        admin.is_admin = True
        db.commit()
    # rows created before accounts existed belong to the admin
    db.query(Project).filter(Project.user_id.is_(None)).update(
        {"user_id": admin.id}, synchronize_session=False)
    db.commit()
    return admin

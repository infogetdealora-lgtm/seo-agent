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


def create_user(db: Session, email: str, password: str | None = None,
                is_admin: bool = False, confirmed: bool = False) -> User:
    """Create an account. Passwordless users get an unusable hash and sign in
    with email codes instead."""
    pw_hash = hash_password(password) if password else "!" + secrets.token_hex(16)
    user = User(email=email.strip().lower(), password_hash=pw_hash,
                is_admin=is_admin, email_confirmed=is_admin or confirmed,
                confirm_token=None if (is_admin or confirmed) else secrets.token_urlsafe(24))
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


# ---- one-time email codes (passwordless signup/login) ----
import datetime as _dt
import hashlib as _hashlib
from app.db.models import EmailCode

_CODE_TTL_MINUTES = 10
_CODE_MAX_ATTEMPTS = 5


def _hash_code(email: str, code: str) -> str:
    key = get_settings().secret_key.encode()
    return hmac.new(key, f"{email}|{code}".encode(), _hashlib.sha256).hexdigest()


def issue_code(db: Session, email: str, purpose: str) -> str:
    """Invalidate previous codes for this email+purpose and issue a new one."""
    email = email.strip().lower()
    db.query(EmailCode).filter_by(email=email, purpose=purpose).delete()
    code = f"{secrets.randbelow(1000000):06d}"
    db.add(EmailCode(email=email, code_hash=_hash_code(email, code),
                     purpose=purpose,
                     expires_at=_dt.datetime.utcnow()
                     + _dt.timedelta(minutes=_CODE_TTL_MINUTES)))
    db.commit()
    return code


def verify_code(db: Session, email: str, purpose: str, code: str) -> bool:
    """True when the code matches a live entry; burns attempts on failure."""
    email = email.strip().lower()
    row = (db.query(EmailCode).filter_by(email=email, purpose=purpose)
           .order_by(EmailCode.id.desc()).first())
    if not row or row.expires_at < _dt.datetime.utcnow():
        return False
    if row.attempts >= _CODE_MAX_ATTEMPTS:
        return False
    if hmac.compare_digest(row.code_hash, _hash_code(email, code.strip())):
        db.delete(row)
        db.commit()
        return True
    row.attempts += 1
    db.commit()
    return False


def seed_admin(db: Session) -> User:
    """Create the env-configured admin on first run; adopt orphaned rows."""
    from app.db.models import Project
    s = get_settings()
    email = s.admin_email.strip().lower()
    admin = db.query(User).filter_by(email=email).first()
    if not admin:
        # No env password means the account can only sign in by code or by
        # resetting the password itself — never with a shared default.
        pw = hash_password(s.admin_password) if s.admin_password else ("!" + secrets.token_hex(16))
        admin = User(email=email, password_hash=pw,
                     is_admin=True, email_confirmed=True)
        db.add(admin)
        db.commit()
        db.refresh(admin)
    else:
        changed = False
        if not admin.is_admin:
            admin.is_admin = True
            changed = True
        # An env password, when one is set, is the source of truth for the
        # seeded admin (rotation). With ADMIN_PASSWORD unset nothing touches
        # the stored hash: the owner's own password stays theirs (parent,
        # 2026-12-05 — Ahmed sets his password himself).
        if s.admin_password and not verify_password(s.admin_password, admin.password_hash):
            admin.password_hash = hash_password(s.admin_password)
            changed = True
        if changed:
            db.commit()
    # rows created before accounts existed belong to the admin
    db.query(Project).filter(Project.user_id.is_(None)).update(
        {"user_id": admin.id}, synchronize_session=False)
    db.commit()
    return admin

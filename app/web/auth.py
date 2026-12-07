"""Multi-user accounts. Session cookie signed with SECRET_KEY; passwords
hashed with PBKDF2-HMAC-SHA256 (stdlib). Admin is seeded from env."""
import hashlib
import hmac
import os
import secrets
from fastapi import Request, Response
from itsdangerous import URLSafeSerializer, BadSignature
from sqlalchemy import func
from sqlalchemy.exc import IntegrityError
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


def find_by_email(db: Session, email: str) -> User | None:
    """The one account for an address, matched case-insensitively.

    Addresses are stored lowercase everywhere, but a row written before that
    rule (or by hand) can differ in case, and a case-sensitive lookup cannot see
    it: the person is told the account does not exist and a second row gets
    created for the same address. The oldest row wins when a legacy duplicate
    already exists, so the account that owns the data is the one that signs in.
    """
    email = (email or "").strip().lower()
    if not email:
        return None
    return (db.query(User).filter(func.lower(User.email) == email)
            .order_by(User.id).first())


def current_user_obj(request: Request, db: Session) -> User | None:
    email = current_user(request)
    if not email:
        return None
    # The cookie carries the row's own address, so an exact match is the
    # deterministic one; the case-insensitive lookup is only the fallback for a
    # cookie written before addresses were normalised.
    # One request reads the same row through this function several times
    # (require_user -> owned_project -> the route itself). Each miss is a
    # network round trip to the database, so the row is kept on the request
    # and reused inside that request only.
    cached = getattr(request.state, "user_obj", None)
    if cached is not None and getattr(cached, "email", None) == email:
        return cached
    user = (db.query(User).filter_by(email=email).first()
            or find_by_email(db, email))
    if not user or not user.is_active:
        return None
    try:
        request.state.user_obj = user
    except Exception:  # noqa: BLE001 - a bare Request in a test has no state
        pass
    return user


def check_credentials(db: Session, email: str, password: str) -> User | None:
    """The row the password belongs to.

    One address can carry a legacy duplicate that differs only in case, and the
    password is what says which row is the person's: the exact-case row is
    tried first, then the rest oldest first. A case-sensitive lookup alone would
    have locked out whoever's password sits on the other row.
    """
    email = (email or "").strip().lower()
    if not email:
        return None
    rows = (db.query(User).filter(func.lower(User.email) == email)
            .order_by(User.id).all())
    rows.sort(key=lambda u: (u.email != email, u.id))
    for u in rows:
        if u.is_active and verify_password(password, u.password_hash):
            return u
    return None


def create_user(db: Session, email: str, password: str | None = None,
                confirmed: bool = False) -> User:
    """Create an account. Passwordless users get an unusable hash and sign in
    with email codes instead."""
    norm = (email or "").strip().lower()
    # Never a second row for one address: creating an account that already
    # exists returns the existing one, so a case difference or a race cannot
    # split someone's data across two accounts.
    existing = find_by_email(db, norm)
    if existing:
        return existing
    pw_hash = hash_password(password) if password else "!" + secrets.token_hex(16)
    # An account created from outside is never an admin. The parameter is
    # gone from this function on purpose: the only way to an admin role is
    # seed_admin (the bootstrap account) or an admin pressing the toggle in
    # the panel, and both of those write an AdminAudit row (2026-12-05).
    user = User(email=norm, password_hash=pw_hash, is_admin=False,
                email_confirmed=confirmed,
                confirm_token=None if confirmed else secrets.token_urlsafe(24))
    db.add(user)
    try:
        db.commit()
    except IntegrityError:
        # Two requests at once, or a unique index on the address: take the row
        # the other request wrote instead of failing the sign-in.
        db.rollback()
        again = find_by_email(db, norm)
        if again:
            return again
        raise
    db.refresh(user)
    return user


# ---- one-time email codes (passwordless signup/login) ----
import datetime as _dt
import hashlib as _hashlib
from app.db.models import EmailCode

# The one account allowed to be an admin (Ahmed). Matched literally: a typo in
# ADMIN_EMAIL must never mint another super admin (2026-12-05).
OWNER_EMAIL = "a7m9deid@gmail.com"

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


def _audit_bootstrap(db: Session, user, action: str) -> None:
    """A role that comes from the environment is still a role change: it gets
    an AdminAudit row like every other one (2026-12-05)."""
    try:
        from app.db.models import AdminAudit
        db.add(AdminAudit(actor_email="seed_admin", action="user.admin.bootstrap",
                          target_user_id=user.id, target_email=user.email,
                          detail={"action": action}))
        db.commit()
    except Exception:  # noqa: BLE001 - an audit failure must not block boot
        db.rollback()


def seed_admin(db: Session) -> User | None:
    """Bootstrap the owner account once, into an installation with no admin.

    Two things went wrong on 2026-12-05 and are fixed here (parent, items
    72/73):
      * the bootstrap ran on every boot, so it could mint or re-promote an
        admin long after the app was set up, and it swept every project with
        no owner on each start;
      * a typo in ADMIN_EMAIL (`a7m9deid@gmail.coml.com`) produced a super
        admin on every deploy.

    So: the first successful bootstrap writes a marker into admin_audit and
    nothing after that ever changes a role or adopts a row again. And the
    function refuses outright when any admin account already exists — a
    running installation belongs to its owner, not to a boot step.
    """
    from app.db.models import AdminAudit, Project

    def _refuse(reason: str, extra: str = "") -> None:
        try:
            from app.core.debuglog import record_error
            record_error(RuntimeError(reason), where="seed_admin",
                         path=(get_settings().admin_email or "(empty)"),
                         method="BOOT", extra=extra[:400])
        except Exception:  # noqa: BLE001 - diagnostics must not block boot
            pass

    s = get_settings()
    owner = db.query(User).filter_by(email=OWNER_EMAIL).first()

    # 1) once per database: the marker is the only thing that decides this
    if db.query(AdminAudit).filter(
            AdminAudit.action == "user.admin.bootstrap").first() is not None:
        return owner

    # 2) an installation that already has an admin is not bootstrapped again
    if db.query(User).filter(User.is_admin.is_(True)).first() is not None:
        _refuse("an admin already exists: seed_admin refuses to run",
                extra="refused=true marker=none")
        return owner

    email = (s.admin_email or "").strip().lower()
    if email != OWNER_EMAIL:
        _refuse("ADMIN_EMAIL does not match the owner account",
                extra="expected=%s refused=true" % OWNER_EMAIL)
        return owner

    admin = owner
    if admin is None:
        # No env password means the account can only sign in by code or by
        # resetting the password itself — never with a shared default.
        pw = hash_password(s.admin_password) if s.admin_password else ("!" + secrets.token_hex(16))
        admin = User(email=OWNER_EMAIL, password_hash=pw,
                     is_admin=True, email_confirmed=True)
        db.add(admin)
        db.commit()
        db.refresh(admin)
        _audit_bootstrap(db, admin, "created")     # writes the once-only marker
    else:
        changed = False
        if not admin.is_admin:
            admin.is_admin = True
            changed = True
        if not admin.is_active:
            admin.is_active = True
            changed = True
        # The stored password is the owner's own and is never rewritten from
        # the environment (parent, 2026-12-05 — Ahmed sets his password
        # himself). The env value only seeds a brand-new account.
        if changed:
            db.commit()
        _audit_bootstrap(db, admin, "promoted" if changed else "present")

    # rows created before accounts existed belong to the admin — once only
    db.query(Project).filter(Project.user_id.is_(None)).update(
        {"user_id": admin.id}, synchronize_session=False)
    db.commit()
    return admin


def _looks_like_owner(email: str) -> bool:
    """A near-miss of the owner address: same mailbox, broken domain."""
    e = (email or "").strip().lower()
    if e == OWNER_EMAIL:
        return True
    local = OWNER_EMAIL.split("@")[0]
    return e.split("@")[0] == local


def demote_stray_admins(db: Session) -> list[str]:
    """Take admin away from any account that is a broken copy of the owner.

    Only near-misses are touched (`gmail.coml.com` and friends): that is the
    account the bootstrap kept minting. Any other admin is reported in the
    error log and left alone, because disabling a colleague's account is the
    owner's decision, not a boot step (2026-12-05).
    """
    from app.db.models import AdminAudit
    stripped: list[str] = []
    try:
        rows = db.query(User).filter(User.is_admin.is_(True)).all()
    except Exception:  # noqa: BLE001
        return stripped
    others = []
    for u in rows:
        e = (u.email or "").strip().lower()
        if e == OWNER_EMAIL:
            continue
        if not _looks_like_owner(e):
            others.append(e)
            continue
        u.is_admin = False
        u.is_active = False
        u.features_locked = True
        stripped.append(e)
        try:
            db.add(AdminAudit(actor_email="seed_admin", action="user.admin.demoted",
                              target_user_id=u.id, target_email=e,
                              detail={"action": "not_the_owner", "is_active": False}))
        except Exception:  # noqa: BLE001
            pass
    if stripped:
        db.commit()
    if others:
        try:
            from app.core.debuglog import record_error
            record_error(RuntimeError("admin accounts other than the owner"),
                         where="seed_admin", path=",".join(others)[:200], method="BOOT",
                         extra="left_alone=true")
        except Exception:  # noqa: BLE001
            pass
    return stripped

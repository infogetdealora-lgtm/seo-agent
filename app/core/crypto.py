"""Secrets encryption at rest (Fernet, key from env). Never log secrets."""
from cryptography.fernet import Fernet
from app.config import get_settings


def _fernet() -> Fernet | None:
    key = get_settings().encryption_key
    return Fernet(key.encode()) if key else None


def encrypt_secret(plain: str) -> str:
    f = _fernet()
    return f.encrypt(plain.encode()).decode() if f else ""


def decrypt_secret(token: str) -> str:
    f = _fernet()
    return f.decrypt(token.encode()).decode() if f and token else ""

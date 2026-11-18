"""Password hashing and opaque token helpers.

* Passwords: Argon2id (memory-hard; the current OWASP recommendation).
* Session / email tokens: 256-bit random values. Only an HMAC-SHA256 of the token
  (peppered with SECRET_KEY) is stored, so a database leak does not leak live sessions.
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
import string

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError

from app.config import settings

_hasher = PasswordHasher()  # argon2id, library defaults (t=3, m=64 MiB, p=4)

MIN_PASSWORD_LENGTH = 8


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(password: str, password_hash: str | None) -> bool:
    if not password_hash:
        return False
    try:
        return _hasher.verify(password_hash, password)
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False


def password_needs_rehash(password_hash: str) -> bool:
    try:
        return _hasher.check_needs_rehash(password_hash)
    except InvalidHashError:
        return True


def password_problem(password: str) -> str | None:
    """Return a human-readable reason the password is too weak, or None."""
    if len(password) < MIN_PASSWORD_LENGTH:
        return f"Use at least {MIN_PASSWORD_LENGTH} characters."
    if password.lower() in {"password", "12345678", "password1", "qwertyui"}:
        return "That password is too common."
    if not any(c.isalpha() for c in password) or not any(c.isdigit() for c in password):
        return "Use a mix of letters and numbers."
    return None


def new_token() -> str:
    """URL-safe 256-bit random token handed to the browser or put in an email link."""
    return secrets.token_urlsafe(32)


def hash_token(token: str) -> str:
    return hmac.new(settings.secret_key.encode(), token.encode(), hashlib.sha256).hexdigest()


_JOIN_ALPHABET = "".join(c for c in string.ascii_uppercase + string.digits if c not in "0O1IL")


def new_join_code(length: int = 8) -> str:
    """Human-friendly team join code, e.g. 'PF-7K2M9Q4X' (no 0/O/1/I/L to avoid confusion)."""
    return "PF-" + "".join(secrets.choice(_JOIN_ALPHABET) for _ in range(length))


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()

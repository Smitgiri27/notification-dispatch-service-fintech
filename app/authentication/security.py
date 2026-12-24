"""Password hashing (bcrypt) and JWT token helpers."""

from __future__ import annotations

from datetime import timedelta
import hashlib
from typing import Any
import uuid

import bcrypt
import jwt

from app.config import get_settings
from app.utils.exceptions import UnauthorizedAppError
from app.utils.time_utils import utc_now


def _prehash_if_long(password: str) -> bytes:
    """Encode password to bytes safely for bcrypt's 72-byte limit."""
    raw = password.encode("utf-8")
    if len(raw) <= 72:
        return raw
    return hashlib.sha256(raw).hexdigest().encode("ascii")


def hash_password(password: str) -> str:
    """Hash a plain-text password using bcrypt with a random salt."""
    salt = bcrypt.gensalt(rounds=12)
    return bcrypt.hashpw(_prehash_if_long(password), salt).decode("utf-8")


def verify_password(plain_password: str, hashed_password: str) -> bool:
    """Verify a plain-text password against a stored bcrypt hash."""
    try:
        return bcrypt.checkpw(_prehash_if_long(plain_password), hashed_password.encode("utf-8"))
    except (ValueError, TypeError):
        return False


def create_access_token(*, subject: str, role: str, username: str) -> tuple[str, int]:
    """Create a signed JWT access token and return ``(token, expires_in_seconds)``."""
    settings = get_settings()
    now = utc_now()
    expires_delta = timedelta(minutes=settings.jwt_access_token_expire_minutes)
    exp = now + expires_delta
    payload: dict[str, Any] = {
        "sub": subject,
        "role": role,
        "username": username,
        "type": "access",
        "jti": str(uuid.uuid4()),
        "iat": int(now.timestamp()),
        "exp": int(exp.timestamp()),
    }
    token = jwt.encode(payload, settings.jwt_secret_key, algorithm=settings.jwt_algorithm)
    return token, int(expires_delta.total_seconds())


def create_refresh_token(*, subject: str, role: str, username: str) -> str:
    """Create a signed JWT refresh token."""
    settings = get_settings()
    now = utc_now()
    exp = now + timedelta(days=settings.jwt_refresh_token_expire_days)
    payload: dict[str, Any] = {
        "sub": subject,
        "role": role,
        "username": username,
        "type": "refresh",
        "jti": str(uuid.uuid4()),
        "iat": int(now.timestamp()),
        "exp": int(exp.timestamp()),
    }
    return jwt.encode(payload, settings.jwt_secret_key, algorithm=settings.jwt_algorithm)


def decode_token(token: str, *, expected_type: str = "access") -> dict[str, Any]:
    """Decode and validate a JWT token, enforcing token type and expiration."""
    settings = get_settings()
    try:
        payload = jwt.decode(
            token,
            settings.jwt_secret_key,
            algorithms=[settings.jwt_algorithm],
            options={"require": ["sub", "exp", "type"]},
        )
    except jwt.ExpiredSignatureError as exc:
        raise UnauthorizedAppError("Token has expired.", code="TOKEN_EXPIRED") from exc
    except jwt.InvalidTokenError as exc:
        raise UnauthorizedAppError("Invalid authentication token.", code="INVALID_TOKEN") from exc

    if payload.get("type") != expected_type:
        raise UnauthorizedAppError(
            f"Invalid token type. Expected '{expected_type}' token.",
            code="INVALID_TOKEN_TYPE",
        )
    return payload

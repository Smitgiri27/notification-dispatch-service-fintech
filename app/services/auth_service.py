"""Authentication business logic."""

from __future__ import annotations

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.authentication.security import (
    create_access_token,
    create_refresh_token,
    decode_token,
    hash_password,
    verify_password,
)
from app.models.user import User
from app.schemas.auth import LoginRequest, RegisterRequest, TokenResponse, UserOut
from app.services.audit_service import record_audit_log
from app.utils.exceptions import ConflictAppError, UnauthorizedAppError
from app.utils.time_utils import utc_now


def register_user(db: Session, payload: RegisterRequest) -> User:
    """Register a new user account with bcrypt password hashing."""
    existing_email = db.execute(
        select(User).where(func.lower(User.email) == payload.email.lower())
    ).scalar_one_or_none()
    if existing_email is not None:
        raise ConflictAppError(
            f"An account with email '{payload.email}' already exists.",
            code="EMAIL_ALREADY_EXISTS",
        )

    existing_username = db.execute(
        select(User).where(func.lower(User.username) == payload.username.lower())
    ).scalar_one_or_none()
    if existing_username is not None:
        raise ConflictAppError(
            f"Username '{payload.username}' is already taken.",
            code="USERNAME_ALREADY_EXISTS",
        )

    now = utc_now()
    user = User(
        email=payload.email.lower(),
        username=payload.username,
        full_name=payload.full_name.strip(),
        hashed_password=hash_password(payload.password),
        role=payload.role,
        is_active=True,
        created_at=now,
        updated_at=now,
    )
    db.add(user)
    db.flush()

    record_audit_log(
        db,
        entity_type="user",
        entity_id=user.id,
        action="USER_REGISTERED",
        actor=user,
        details={"email": user.email, "username": user.username, "role": user.role},
    )
    db.commit()
    db.refresh(user)
    return user


def authenticate_user(db: Session, payload: LoginRequest) -> TokenResponse:
    """Verify credentials and issue JWT access + refresh tokens."""
    user = db.execute(
        select(User).where(func.lower(User.email) == payload.email.lower())
    ).scalar_one_or_none()
    if user is None or user.is_deleted or not user.is_active:
        raise UnauthorizedAppError("Invalid email or password.", code="INVALID_CREDENTIALS")
    if not verify_password(payload.password, user.hashed_password):
        raise UnauthorizedAppError("Invalid email or password.", code="INVALID_CREDENTIALS")

    access_token, expires_in = create_access_token(
        subject=user.id,
        role=user.role,
        username=user.username,
    )
    refresh_token = create_refresh_token(
        subject=user.id,
        role=user.role,
        username=user.username,
    )
    record_audit_log(
        db,
        entity_type="user",
        entity_id=user.id,
        action="USER_LOGGED_IN",
        actor=user,
        details={"email": user.email},
    )
    db.commit()

    return TokenResponse(
        access_token=access_token,
        refresh_token=refresh_token,
        token_type="bearer",
        expires_in=expires_in,
        user=UserOut.model_validate(user),
    )


def refresh_tokens(db: Session, refresh_token: str) -> TokenResponse:
    """Validate a refresh token and mint a fresh access + refresh token pair."""
    payload = decode_token(refresh_token, expected_type="refresh")
    user_id = str(payload.get("sub", ""))
    user = db.get(User, user_id)
    if user is None or user.is_deleted or not user.is_active:
        raise UnauthorizedAppError("User account is inactive, deleted, or not found.", code="USER_INACTIVE")

    access_token, expires_in = create_access_token(
        subject=user.id,
        role=user.role,
        username=user.username,
    )
    new_refresh_token = create_refresh_token(
        subject=user.id,
        role=user.role,
        username=user.username,
    )
    return TokenResponse(
        access_token=access_token,
        refresh_token=new_refresh_token,
        token_type="bearer",
        expires_in=expires_in,
        user=UserOut.model_validate(user),
    )

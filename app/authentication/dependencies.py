"""FastAPI authentication and role-based authorization dependencies."""

from __future__ import annotations

from fastapi import Depends
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from app.authentication.security import decode_token
from app.database import get_db
from app.models.user import User
from app.utils.exceptions import ForbiddenAppError, UnauthorizedAppError

bearer_scheme = HTTPBearer(auto_error=False, description="Paste your JWT access token here")


def get_current_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
    db: Session = Depends(get_db),
) -> User:
    """Resolve and validate the authenticated user from the Bearer JWT token."""
    if credentials is None or credentials.scheme.lower() != "bearer" or not credentials.credentials:
        raise UnauthorizedAppError("Missing Bearer authentication token.", code="MISSING_TOKEN")

    payload = decode_token(credentials.credentials, expected_type="access")
    user_id = payload.get("sub")
    if not user_id:
        raise UnauthorizedAppError("Token subject is missing.", code="INVALID_TOKEN")

    user = db.get(User, str(user_id))
    if user is None or user.is_deleted or not user.is_active:
        raise UnauthorizedAppError("User account is inactive, deleted, or not found.", code="USER_INACTIVE")
    return user


def require_admin(current_user: User = Depends(get_current_user)) -> User:
    """Restrict access to authorized administrators."""
    if current_user.role != "admin":
        raise ForbiddenAppError("Administrator privileges are required for this operation.")
    return current_user

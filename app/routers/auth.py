"""Authentication REST endpoints."""

from __future__ import annotations

from fastapi import APIRouter, Depends, status
from sqlalchemy.orm import Session

from app.authentication.dependencies import get_current_user
from app.database import get_db
from app.models.user import User
from app.schemas.auth import LoginRequest, RefreshRequest, RegisterRequest, TokenResponse, UserOut
from app.schemas.common import ApiResponse, ErrorResponse
from app.services.auth_service import authenticate_user, refresh_tokens, register_user

router = APIRouter(prefix="/auth", tags=["Authentication"])


@router.post(
    "/register",
    response_model=ApiResponse[UserOut],
    status_code=status.HTTP_201_CREATED,
    summary="Register a new user account",
    responses={
        409: {"model": ErrorResponse, "description": "Duplicate email or username"},
        422: {"model": ErrorResponse, "description": "Validation error"},
    },
)
def register(payload: RegisterRequest, db: Session = Depends(get_db)) -> ApiResponse[UserOut]:
    """Create a new user (or admin) account with bcrypt-hashed password storage."""
    user = register_user(db, payload)
    return ApiResponse(data=UserOut.model_validate(user), message="User registered successfully.")


@router.post(
    "/login",
    response_model=ApiResponse[TokenResponse],
    summary="Authenticate and obtain JWT tokens",
    responses={401: {"model": ErrorResponse, "description": "Invalid credentials"}},
)
def login(payload: LoginRequest, db: Session = Depends(get_db)) -> ApiResponse[TokenResponse]:
    """Authenticate with email and password to receive access and refresh JWT tokens."""
    token_data = authenticate_user(db, payload)
    return ApiResponse(data=token_data, message="Login successful.")


@router.post(
    "/refresh",
    response_model=ApiResponse[TokenResponse],
    summary="Refresh JWT access token",
    responses={401: {"model": ErrorResponse, "description": "Invalid or expired refresh token"}},
)
def refresh(payload: RefreshRequest, db: Session = Depends(get_db)) -> ApiResponse[TokenResponse]:
    """Exchange a valid refresh token for a new access and refresh token pair."""
    token_data = refresh_tokens(db, payload.refresh_token)
    return ApiResponse(data=token_data, message="Token refreshed successfully.")


@router.get(
    "/me",
    response_model=ApiResponse[UserOut],
    summary="Get current authenticated user profile",
    responses={401: {"model": ErrorResponse, "description": "Missing or invalid Bearer token"}},
)
def me(current_user: User = Depends(get_current_user)) -> ApiResponse[UserOut]:
    """Return the profile of the currently authenticated user."""
    return ApiResponse(data=UserOut.model_validate(current_user))

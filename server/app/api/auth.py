from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Request, status

from app.core.config import Settings
from app.core.security import (
    create_access_token,
    get_current_user,
    hash_password,
    verify_password,
)
from app.db.store import DataStore, DuplicateError
from app.models.schemas import AuthResponse, LoginRequest, SignupRequest, UserPublic

router = APIRouter(prefix="/api/auth", tags=["auth"])


@router.post("/signup", response_model=AuthResponse, status_code=status.HTTP_201_CREATED)
async def signup(payload: SignupRequest, request: Request) -> AuthResponse:
    store: DataStore = request.app.state.store
    settings: Settings = request.app.state.settings
    pw_hash = hash_password(payload.password)
    try:
        user = await store.create_user(
            email=payload.email,
            name=payload.name,
            password_hash=pw_hash,
            role="fan",
        )
    except DuplicateError as error:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Email already registered",
        ) from error

    token = create_access_token(user.id, user.email, user.name, user.role, settings)
    return AuthResponse(
        token=token,
        user=UserPublic(id=user.id, email=user.email, name=user.name, role=user.role),
    )


@router.post("/login", response_model=AuthResponse)
async def login(payload: LoginRequest, request: Request) -> AuthResponse:
    store: DataStore = request.app.state.store
    settings: Settings = request.app.state.settings
    user = await store.get_user_by_email(payload.email)
    if user is None or not verify_password(payload.password, user.password_hash):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password",
        )
    token = create_access_token(user.id, user.email, user.name, user.role, settings)
    return AuthResponse(
        token=token,
        user=UserPublic(id=user.id, email=user.email, name=user.name, role=user.role),
    )


@router.get("/me", response_model=UserPublic)
async def me(user: Annotated[dict[str, Any], Depends(get_current_user)]) -> UserPublic:
    return UserPublic(
        id=str(user["sub"]),
        email=str(user["email"]),
        name=str(user["name"]),
        role="admin" if user.get("role") == "admin" else "fan",
    )

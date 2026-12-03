"""Minimal bearer identity adapter; replace with an OIDC verifier in production."""

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

import jwt
from fastapi import Cookie, Depends, Header, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import User
from app.db.session import get_db
from app.config import get_settings

settings = get_settings()
SESSION_COOKIE = "parcel_registry_session"


@dataclass(frozen=True)
class AuthenticatedUser:
    id: object
    external_id: str
    role: str
    display_name: str | None
    # ((district, block | None), ...); empty means state-wide. Only reviewers are restricted.
    jurisdictions: tuple = ()
    department: str | None = None

    @property
    def restricted(self) -> bool:
        return self.role == "reviewer" and bool(self.jurisdictions)


def create_access_token(external_id: str, *, minutes: int, authentication_method: str = "local") -> str:
    now = datetime.now(timezone.utc)
    return jwt.encode(
        {
            "sub": external_id,
            "iat": now,
            "exp": now + timedelta(minutes=minutes),
            "iss": settings.auth_issuer,
            "aud": settings.auth_audience,
            "authentication_method": authentication_method,
        },
        settings.auth_secret,
        algorithm="HS256",
    )


def get_current_user(
    authorization: str | None = Header(None),
    session_token: str | None = Cookie(None, alias=SESSION_COOKIE),
    db: Session = Depends(get_db),
) -> AuthenticatedUser:
    if authorization:
        if not authorization.startswith("Bearer "):
            raise HTTPException(status_code=401, detail="Authentication required.")
        token = authorization[7:].strip()
    else:
        token = session_token
    if not token:
        raise HTTPException(status_code=401, detail="Authentication required.")
    try:
        claims = jwt.decode(
            token, settings.auth_secret, algorithms=["HS256"],
            issuer=settings.auth_issuer, audience=settings.auth_audience,
            options={"require": ["sub", "iat", "exp", "iss", "aud"]},
        )
        external_id = claims["sub"]
        if not settings.local_auth_enabled and claims.get("authentication_method") != "oidc":
            raise jwt.InvalidTokenError("Local sessions are disabled")
    except (jwt.PyJWTError, KeyError):
        raise HTTPException(status_code=401, detail="Invalid authentication token.")
    user = db.scalar(select(User).where(User.external_id == external_id))
    if user is None:
        raise HTTPException(status_code=401, detail="Invalid authentication token.")
    from app.db.jurisdiction_models import UserJurisdiction
    rows = db.scalars(select(UserJurisdiction).where(UserJurisdiction.user_id == user.id)
                      .order_by(UserJurisdiction.district, UserJurisdiction.block)).all()
    return AuthenticatedUser(
        user.id, user.external_id, user.role, user.display_name,
        tuple((row.district, row.block) for row in rows),
        next((row.department for row in rows if row.department), None),
    )


def require_admin(user: AuthenticatedUser = Depends(get_current_user)) -> AuthenticatedUser:
    if user.role != "admin":
        raise HTTPException(status_code=403, detail="Administrator role required.")
    return user


def require_reviewer(user: AuthenticatedUser = Depends(get_current_user)) -> AuthenticatedUser:
    if user.role not in {"reviewer", "admin"}:
        raise HTTPException(status_code=403, detail="Reviewer or administrator role required.")
    return user

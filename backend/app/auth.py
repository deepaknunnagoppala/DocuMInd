from dataclasses import dataclass
from fastapi import Header, HTTPException, status
from supabase import create_client

from app.config import get_settings


@dataclass
class AuthenticatedUser:
    """Verified Supabase user extracted from the request Bearer JWT."""

    id: str
    email: str | None
    access_token: str


def get_current_user(authorization: str | None = Header(default=None)) -> AuthenticatedUser:
    """Validate the Supabase access token via Supabase Auth and return the user."""
    settings = get_settings()
    if not settings.supabase_configured:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Supabase is not configured on the backend.",
        )

    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing or invalid Authorization header.",
            headers={"WWW-Authenticate": "Bearer"},
        )

    token = authorization.removeprefix("Bearer ").strip()
    if not token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Empty bearer token.",
            headers={"WWW-Authenticate": "Bearer"},
        )

    try:
        client = create_client(settings.supabase_url, settings.supabase_key)
        user_response = client.auth.get_user(jwt=token)
        user = getattr(user_response, "user", None)
        if not user or not getattr(user, "id", None):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid or expired session token.",
                headers={"WWW-Authenticate": "Bearer"},
            )
        return AuthenticatedUser(
            id=str(user.id),
            email=getattr(user, "email", None),
            access_token=token,
        )
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=f"Authentication failed: {exc}",
            headers={"WWW-Authenticate": "Bearer"},
        ) from exc


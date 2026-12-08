"""On-behalf-of-user (OBO) authorization.

The Databricks Apps proxy authenticates the browser session and forwards the
signed-in user's downscoped OAuth token in `X-Forwarded-Access-Token`, plus
identity headers. We use that token for every data call (SQL warehouse, Unity
Catalog, Genie) so Unity Catalog grants are enforced per user, never via a
shared service principal.

Rules:
  * Fail closed: in databricks mode a missing token is a 401, not a fallback.
  * The token lives only for the request. It is never logged or stored.
"""

from __future__ import annotations

from dataclasses import dataclass

from fastapi import Depends, HTTPException, Request, status

from .config import Settings, get_settings


@dataclass(frozen=True)
class UserContext:
    email: str
    user_name: str
    access_token: str | None  # None only in demo mode

    def __repr__(self) -> str:  # keep the token out of logs and tracebacks
        return f"UserContext(email={self.email!r}, token={'***' if self.access_token else None})"


def get_user(request: Request, settings: Settings = Depends(get_settings)) -> UserContext:
    if not settings.is_databricks:
        return UserContext(email="demo.user@example.com", user_name="Demo User", access_token=None)

    token = request.headers.get("x-forwarded-access-token")
    if not token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing forwarded user token. Enable user authorization on the app.",
        )
    email = request.headers.get("x-forwarded-email", "unknown")
    user_name = request.headers.get("x-forwarded-preferred-username", email)
    return UserContext(email=email, user_name=user_name, access_token=token)

import hmac
from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta

from fastapi import Depends, Request
from pydantic import BaseModel
from sqlalchemy.orm import Session

from chronos_x.auth import sessions
from chronos_x.core.config import limit, limiter
from chronos_x.core.errors import ApiError
from chronos_x.core.settings import get_settings
from chronos_x.db.session import transaction
from chronos_x.observability.audit import audit

COOKIE = "chronos_session"
UNSAFE = {"POST", "PUT", "PATCH", "DELETE"}


class RequestBody(BaseModel, extra="forbid"):
    """A misspelt field is an error: ignoring `cutoff` would silently freeze a different instant."""


def db() -> Iterator[Session]:
    with transaction() as s:
        yield s


def principal(request: Request, s: Session = Depends(db, scope="function")) -> sessions.Principal:
    token = request.cookies.get(COOKIE)
    p = sessions.resolve(s, token) if token else None
    if p is None:
        raise ApiError(401, "unauthenticated", "sign in required")
    if request.method in UNSAFE:
        sent = request.headers.get("x-csrf-token", "")
        if not hmac.compare_digest(sent, p.csrf_token):
            raise ApiError(403, "csrf", "missing or invalid CSRF token")
    limiter.check(f"identity:{p.identity_id}", limit({}, "requests_per_minute"))
    return p


def require(permission: str) -> Callable[..., sessions.Principal]:
    def dep(p: sessions.Principal = Depends(principal)) -> sessions.Principal:
        if permission not in p.permissions:
            # Denials are audited in their own transaction so they survive the request rollback.
            with transaction(p.tenant_id) as s2:
                audit(s2, "access_denied", "denied", tenant_id=p.tenant_id,
                      actor_id=p.identity_id, permission=permission, role=p.role)  # fmt: skip
            raise ApiError(403, "forbidden", f"role '{p.role}' may not {permission}")
        return p

    return dep


def require_recent(permission: str) -> Callable[..., sessions.Principal]:
    """`require`, plus a recent proof of identity, so an unattended browser cannot export or approve."""

    def dep(p: sessions.Principal = Depends(require(permission))) -> sessions.Principal:
        if p.confirmed_at + timedelta(minutes=get_settings().step_up_minutes) <= datetime.now(UTC):
            raise ApiError(403, "step_up_required", "confirm your identity to continue")
        return p

    return dep

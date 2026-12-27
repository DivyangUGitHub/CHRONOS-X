"""Local demo identities (Argon2id) and server-side revocable sessions.

The cookie carries a random token; only its SHA-256 is stored, so a database read does not
yield usable session credentials.
"""

import hashlib
import secrets
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from argon2 import PasswordHasher
from argon2.exceptions import VerificationError
from sqlalchemy import text, update
from sqlalchemy.orm import Session

from chronos_x.auth.permissions import effective
from chronos_x.core.settings import get_settings
from chronos_x.db.models import Identity, Membership, Tenant
from chronos_x.db.models import Session as DbSession
from chronos_x.db.session import set_tenant

_hasher = PasswordHasher()  # argon2-cffi defaults to Argon2id
_DUMMY = _hasher.hash("timing-equaliser")


def hash_password(pw: str) -> str:
    return _hasher.hash(pw)


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


@dataclass(frozen=True)
class Principal:
    identity_id: uuid.UUID
    email: str
    display_name: str
    tenant_id: uuid.UUID
    tenant_slug: str
    tenant_name: str
    role: str
    permissions: frozenset[str]
    session_id: str
    csrf_token: str
    confirmed_at: datetime


def authenticate(s: Session, email: str, password: str) -> uuid.UUID | None:
    row = s.execute(
        text("SELECT id, password_hash FROM auth_identity(:e)"), {"e": email.strip().lower()}
    ).first()
    try:
        _hasher.verify(row.password_hash if row else _DUMMY, password)
    except VerificationError:
        return None
    return row.id if row else None


def find_identity(s: Session, email: str) -> uuid.UUID | None:
    return s.scalar(text("SELECT id FROM auth_identity(:e)"), {"e": email.strip().lower()})


def _enter(s: Session, sql: str, **params: object) -> uuid.UUID | None:
    """Resolve a tenant through a SECURITY DEFINER lookup, then scope the transaction to it."""
    tenant_id = s.scalar(text(sql), params)
    if tenant_id is not None:
        set_tenant(s, tenant_id)
    return tenant_id


def open_session(s: Session, identity_id: uuid.UUID) -> tuple[str, DbSession]:
    tenant_id = _enter(s, "SELECT auth_membership(:i)", i=identity_id)
    if tenant_id is None:
        raise PermissionError("identity has no membership")
    st = get_settings()
    now = datetime.now(UTC)
    token = secrets.token_urlsafe(32)  # fresh ID on every login (rotation)
    row = DbSession(id=token_hash(token), identity_id=identity_id, tenant_id=tenant_id,
                    csrf_token=secrets.token_urlsafe(24), last_seen_at=now,
                    expires_at=now + timedelta(hours=st.session_absolute_hours))  # fmt: skip
    s.add(row)
    return token, row


def resolve(s: Session, token: str) -> Principal | None:
    st = get_settings()
    now = datetime.now(UTC)
    if _enter(s, "SELECT auth_session(:t)", t=token_hash(token)) is None:
        return None
    row = s.get(DbSession, token_hash(token))
    if row is None or row.revoked_at or row.expires_at <= now:
        return None
    if row.last_seen_at + timedelta(minutes=st.session_idle_minutes) <= now:
        row.revoked_at = now
        return None
    m = s.get(Membership, (row.tenant_id, row.identity_id))
    if m is None:  # membership removed after login -> session dies
        row.revoked_at = now
        return None
    row.last_seen_at = now
    ident, tenant = s.get(Identity, row.identity_id), s.get(Tenant, row.tenant_id)
    assert ident and tenant
    return Principal(ident.id, ident.email, ident.display_name, tenant.id, tenant.slug,
                     tenant.name, m.role, effective(m.role, m.revoked), row.id,
                     row.csrf_token, row.confirmed_at)  # fmt: skip


def is_active(s: Session, token: str) -> bool:
    """Read-only check for long-lived streams: no last_seen update, so no row-lock contention."""
    if _enter(s, "SELECT auth_session(:t)", t=token_hash(token)) is None:
        return False
    row = s.get(DbSession, token_hash(token))
    now = datetime.now(UTC)
    idle = timedelta(minutes=get_settings().session_idle_minutes)
    return bool(
        row and not row.revoked_at and row.expires_at > now and row.last_seen_at + idle > now
    )


def revoke(s: Session, session_id: str) -> None:
    s.execute(
        update(DbSession).where(DbSession.id == session_id).values(revoked_at=datetime.now(UTC))
    )

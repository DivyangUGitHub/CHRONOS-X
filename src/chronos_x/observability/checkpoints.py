"""Tamper evidence for the audit trail.

A checkpoint is a signed file with one digest per tenant over every event up to an ID, chained to the
previous checkpoint. It lives outside the database, so a database owner who edits an old event cannot
also hide it. Trust limit: someone holding both the database and the signing key can forge both.
"""

import hashlib
import json
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from cryptography.exceptions import InvalidSignature
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from chronos_x.core.settings import get_settings
from chronos_x.db.models import AuditEvent, Tenant
from chronos_x.mlops.artifacts import canonical, release_key


def _dir() -> Path:
    return get_settings().data_dir / "checkpoints"


def tenant_digest(s: Session, tenant_id: uuid.UUID | None, through: int) -> tuple[int, str]:
    h, n = hashlib.sha256(), 0
    q = select(AuditEvent).where(AuditEvent.id <= through, AuditEvent.tenant_id == tenant_id)
    if tenant_id is None:
        q = select(AuditEvent).where(AuditEvent.id <= through, AuditEvent.tenant_id.is_(None))
    for e in s.scalars(q.order_by(AuditEvent.id).execution_options(yield_per=1000)):
        n += 1
        h.update(canonical([e.id, e.actor_id, e.action, e.outcome, e.object_type, e.object_id, e.detail,
                            e.created_at.astimezone(UTC).isoformat()]))  # fmt: skip
    return n, h.hexdigest()


def latest() -> dict[str, Any] | None:
    """The newest checkpoint whose signature verifies; an invalid one raises ValueError."""
    files = sorted(_dir().glob("*.json"))
    if not files:
        return None
    body = files[-1].read_bytes()
    try:
        release_key().public_key().verify(files[-1].with_suffix(".sig").read_bytes(), body)
    except (InvalidSignature, OSError):
        raise ValueError(f"checkpoint {files[-1].name} has no valid signature") from None
    return json.loads(body) | {"digest": hashlib.sha256(body).hexdigest()}


def write(s: Session) -> dict[str, Any]:
    """Owner session. Call while the API is quiet or accept that in-flight events join the next one."""
    previous = latest()
    through = s.scalar(select(func.max(AuditEvent.id))) or 0
    body = {
        "through": through, "created_at": datetime.now(UTC).isoformat(),
        "previous": previous["digest"] if previous else None,
        "tenants": {str(t): tenant_digest(s, t, through)
                    for t in [*s.scalars(select(Tenant.id).order_by(Tenant.id)), None]},
    }  # fmt: skip
    _dir().mkdir(parents=True, exist_ok=True)
    path = _dir() / f"{through:012d}-{datetime.now(UTC):%Y%m%dT%H%M%S%f}.json"
    raw = canonical(body)
    path.write_bytes(raw)
    path.with_suffix(".sig").write_bytes(release_key().sign(raw))
    return body


def verify(s: Session, tenant_id: uuid.UUID) -> dict[str, Any]:
    """Compare one tenant's stored events with the newest checkpoint."""
    try:
        cp = latest()
    except ValueError as e:
        return {"status": "INVALID_CHECKPOINT", "message": str(e)}
    if cp is None or str(tenant_id) not in cp["tenants"]:
        return {
            "status": "NO_CHECKPOINT",
            "message": "run `chronos audit-checkpoint` to create one",
        }
    want = cp["tenants"][str(tenant_id)]
    n, digest = tenant_digest(s, tenant_id, cp["through"])
    ok = [n, digest] == want
    return {"status": "INTACT" if ok else "MODIFIED", "events": want[0], "found": n,
            "through": cp["through"], "checkpoint_at": cp["created_at"], "digest": want[1]}  # fmt: skip

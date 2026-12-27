"""Append-only audit trail. Never pass raw data rows or secrets in `detail`."""

import uuid
from typing import Any

from sqlalchemy.orm import Session

from chronos_x.db.models import AuditEvent


def audit(
    s: Session,
    action: str,
    outcome: str,
    *,
    tenant_id: uuid.UUID | None = None,
    actor_id: uuid.UUID | None = None,
    object_type: str | None = None,
    object_id: object = None,
    **detail: Any,
) -> None:
    s.add(AuditEvent(tenant_id=tenant_id, actor_id=actor_id, action=action, outcome=outcome,
                     object_type=object_type, object_id=None if object_id is None else str(object_id),
                     detail=detail))  # fmt: skip

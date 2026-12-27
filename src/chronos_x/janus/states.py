"""Adaptation state machine. A transition not listed here is refused, whoever asks for it."""

from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy.orm import Session

from chronos_x.core.errors import ApiError
from chronos_x.db.models import JanusState, JanusTransition

SYSTEM, ENGINEER, REVIEWER, ADMIN = "system", "ml_engineer", "reviewer", "tenant_admin"
PAUSERS = {SYSTEM, ENGINEER, REVIEWER, ADMIN}
TRANSITIONS: dict[tuple[str, str], set[str]] = {
    ("HEALTHY", "WATCH"): {SYSTEM},
    ("WATCH", "HEALTHY"): {SYSTEM},
    ("WATCH", "DEGRADED"): {SYSTEM},
    ("DEGRADED", "WATCH"): {SYSTEM},
    ("DEGRADED", "TRAINING"): {SYSTEM, ENGINEER},
    ("HEALTHY", "TRAINING"): {ENGINEER},
    ("WATCH", "TRAINING"): {ENGINEER},
    ("PROMOTED", "TRAINING"): {ENGINEER},
    ("ROLLED_BACK", "TRAINING"): {ENGINEER},
    ("TRAINING", "SHADOW"): {SYSTEM},
    ("TRAINING", "DEGRADED"): {SYSTEM},
    ("SHADOW", "REVIEW"): {SYSTEM},
    ("SHADOW", "WATCH"): {SYSTEM},
    ("REVIEW", "PROMOTED"): {REVIEWER},
    ("REVIEW", "WATCH"): {REVIEWER, SYSTEM},
    ("REVIEW", "ROLLED_BACK"): {SYSTEM},
    ("PROMOTED", "HEALTHY"): {SYSTEM},
    ("PROMOTED", "WATCH"): {SYSTEM},
    ("PROMOTED", "ROLLED_BACK"): {REVIEWER},
    ("HEALTHY", "ROLLED_BACK"): {REVIEWER},
    ("WATCH", "ROLLED_BACK"): {REVIEWER},
    ("DEGRADED", "ROLLED_BACK"): {REVIEWER},
    ("ROLLED_BACK", "WATCH"): {SYSTEM},
    ("ROLLED_BACK", "HEALTHY"): {SYSTEM},
}
STATES = {s for pair in TRANSITIONS for s in pair} | {"PAUSED"}


def permitted(old: str, new: str, actor: str) -> bool:
    if new == "PAUSED":
        return old != "PAUSED" and actor in PAUSERS
    if old == "PAUSED":  # only people resume, and only into WATCH
        return new == "WATCH" and actor in PAUSERS - {SYSTEM}
    return actor in TRANSITIONS.get((old, new), set())


def current(s: Session, tenant_id: UUID, lock: bool = False) -> JanusState:
    row = s.get(JanusState, tenant_id, with_for_update=lock)
    if row is None:
        row = JanusState(tenant_id=tenant_id, state="HEALTHY", retrains_used=0)
        s.add(row)
        s.flush()
    return row


def move(
    s: Session, tenant_id: UUID, new: str, reason: str, actor: str, actor_id: UUID | None = None
) -> JanusState:
    row = current(s, tenant_id, lock=True)
    if not permitted(row.state, new, actor):
        raise ApiError(409, "invalid_transition", f"{actor} may not move {row.state} to {new}")
    s.add(JanusTransition(tenant_id=tenant_id, from_state=row.state, to_state=new,
                          reason=reason[:1000], actor=actor, actor_id=actor_id))  # fmt: skip
    row.paused_from = row.state if new == "PAUSED" else None
    row.state, row.updated_at = new, datetime.now(UTC)
    s.flush()
    return row

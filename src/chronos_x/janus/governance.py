"""Promotion, rejection and rollback of the champion. Called by the API with human principals only:
the worker's database role has no write access to approvals or aliases."""

import uuid
from datetime import UTC, date, datetime, timedelta

import numpy as np
from sqlalchemy import select
from sqlalchemy.orm import Session

from chronos_x.chronos.interfaces import QUANTILES
from chronos_x.chronos.selection.origins import history_as_of
from chronos_x.core.config import load_config
from chronos_x.core.errors import ApiError
from chronos_x.db import repositories as repo
from chronos_x.db.models import Approval, ModelAlias, ModelVersion, Series, Tenant
from chronos_x.janus import states
from chronos_x.janus.jobs import artifact_path, calibrations
from chronos_x.mlops.artifacts import ArtifactRejected, digest, load_bundle, read_manifest


def propose(s: Session, tenant_id: uuid.UUID, version: ModelVersion, actor: uuid.UUID) -> Approval:
    s.refresh(version, with_for_update=True)
    if version.state == "REVIEW":  # an expired request may be made again; an open one may not
        stale = s.scalars(select(Approval).where(Approval.version_id == version.id, Approval.decision == "PENDING")
                          .with_for_update()).all()  # fmt: skip
        if any(a.expires_at > datetime.now(UTC) for a in stale):
            raise ApiError(409, "already_proposed", "this version already waits for a reviewer")
        for a in stale:
            a.decision = "EXPIRED"
    elif version.state != "SHADOW":
        raise ApiError(409, "not_eligible", f"version is {version.state}; only shadowed versions can be proposed")  # fmt: skip
    if not version.evidence:
        raise ApiError(409, "not_eligible", f"version is {version.state}; only shadowed versions can be proposed")  # fmt: skip
    if version.evidence["decision"] != "REVIEW":
        raise ApiError(409, "held", "; ".join(version.evidence["reasons"]))
    rules = load_config("promotion")
    assert version.evidence_digest
    a = Approval(tenant_id=tenant_id, version_id=version.id, artifact_digest=version.artifact_digest,
                 evidence_digest=version.evidence_digest, protocol_digest=digest(rules),
                 requested_by=actor, decision="PENDING",
                 expires_at=datetime.now(UTC) + timedelta(hours=rules["approval_ttl_hours"]))  # fmt: skip
    version.state = "REVIEW"
    s.add(a)
    s.flush()
    return a


def smoke_check(s: Session, tenant_id: uuid.UUID, version: ModelVersion) -> None:
    """Load the exact artifact and forecast seven days for every member. Raises on any defect."""
    path = artifact_path(version.artifact_key)
    bundle = load_bundle(path, version.artifact_digest)
    cal = calibrations(read_manifest(path))
    tenant = s.get(Tenant, tenant_id)
    assert tenant and tenant.sim_date
    cutoff = repo.workspace_cutoff(tenant)
    targets = [tenant.sim_date + timedelta(i) for i in range(1, 8)]
    for ser in s.scalars(select(Series).where(Series.tenant_id == tenant_id, Series.key.in_(bundle))):  # fmt: skip
        h = history_as_of(repo.ledger(s, tenant_id, ser.id, cutoff), cutoff,
                          repo.covariate_book(s, tenant_id, ser.id, cutoff))  # fmt: skip
        q = _predict(bundle[ser.key], h, targets)
        if ser.key in cal:
            q = cal[ser.key].apply(q, QUANTILES)
        top = 10 * float(np.nanmax(h.values))
        if not np.isfinite(q).all() or (np.diff(q, axis=1) < 0).any() or (q < 0).any() or q.max() > top:  # fmt: skip
            raise ArtifactRejected(f"{ser.key}: smoke forecast is not usable")


def _predict(model, h, targets: list[date]) -> np.ndarray:  # type: ignore[no-untyped-def]
    model.rebase(h)
    return model.predict(targets, QUANTILES)


def _switch(s: Session, tenant_id: uuid.UUID, to: ModelVersion) -> ModelVersion | None:
    alias = s.get(ModelAlias, (tenant_id, "champion"), with_for_update=True)
    old = s.get(ModelVersion, alias.version_id) if alias else None
    if alias:
        alias.previous_id, alias.version_id = alias.version_id, to.id
        alias.updated_at = datetime.now(UTC)
    else:
        s.add(ModelAlias(tenant_id=tenant_id, alias="champion", version_id=to.id))
    if old:
        old.state = "ARCHIVED"
    to.state = "CHAMPION"
    s.flush()
    return old


def decide(
    s: Session, tenant_id: uuid.UUID, approval_id: uuid.UUID, actor: uuid.UUID, approve: bool,
    artifact_digest: str, evidence_digest: str, reason: str,
) -> tuple[Approval, ModelVersion, str]:  # fmt: skip
    """Returns the outcome: promoted, rejected or rolled_back (failed post-switch check)."""
    a = s.get(Approval, approval_id, with_for_update=True)
    if a is None or a.tenant_id != tenant_id:
        raise ApiError(404, "not_found", "approval not found")
    v = s.get(ModelVersion, a.version_id, with_for_update=True)
    assert v
    if actor in (a.requested_by, v.created_by):
        raise ApiError(403, "self_approval", "a different person must review this candidate")
    if a.decision != "PENDING":
        raise ApiError(409, "already_decided", f"approval is {a.decision}")
    if a.expires_at <= datetime.now(UTC):
        raise ApiError(409, "approval_expired", "the approval window has ended; propose again")
    current = (v.artifact_digest, digest(v.evidence))
    if (artifact_digest, evidence_digest) != (a.artifact_digest, a.evidence_digest) or current != (
        a.artifact_digest,
        a.evidence_digest,
    ):
        raise ApiError(409, "digest_mismatch", "artifact or evidence differs from what was proposed")  # fmt: skip
    if digest(load_config("promotion")) != a.protocol_digest:
        raise ApiError(409, "protocol_changed", "promotion rules changed since the proposal")
    a.decided_by, a.decided_at, a.reason = actor, datetime.now(UTC), reason
    if not approve:
        a.decision, v.state = "REJECTED", "REJECTED"
        if (
            states.current(s, tenant_id, lock=True).state == "REVIEW"
        ):  # a paused workspace stays paused
            states.move(s, tenant_id, "WATCH", f"v{v.number} rejected: {reason}", states.REVIEWER, actor)  # fmt: skip
        return a, v, "rejected"
    a.decision = "APPROVED"
    old = _switch(s, tenant_id, v)
    try:
        smoke_check(s, tenant_id, v)
    except (ArtifactRejected, ValueError) as e:
        # Restore the alias; the previous bundle carries its own model, features and calibration.
        alias = s.get(ModelAlias, (tenant_id, "champion"))
        assert alias
        if old:
            alias.version_id, alias.previous_id, old.state = old.id, None, "CHAMPION"
        else:
            s.delete(alias)
        v.state = "REJECTED"
        states.move(s, tenant_id, "ROLLED_BACK", f"v{v.number} failed its post-switch check: {e}", states.SYSTEM)  # fmt: skip
        s.flush()
        return a, v, "rolled_back"
    states.move(s, tenant_id, "PROMOTED", f"v{v.number} approved: {reason}", states.REVIEWER, actor)
    return a, v, "promoted"


def rollback(
    s: Session, tenant_id: uuid.UUID, version: ModelVersion, actor: uuid.UUID, reason: str
) -> ModelVersion:
    alias = s.get(ModelAlias, (tenant_id, "champion"), with_for_update=True)
    if alias is None or alias.version_id != version.id:
        raise ApiError(409, "not_champion", "only the current champion can be rolled back")
    previous = s.get(ModelVersion, alias.previous_id) if alias.previous_id else None
    if previous is None:
        raise ApiError(409, "no_previous", "there is no earlier verified champion to restore")
    try:
        smoke_check(s, tenant_id, previous)
    except (ArtifactRejected, ValueError) as e:
        raise ApiError(409, "previous_unusable", f"the earlier bundle failed verification: {e}") from e  # fmt: skip
    alias.version_id, alias.previous_id, alias.updated_at = previous.id, None, datetime.now(UTC)
    version.state, previous.state = "ARCHIVED", "CHAMPION"
    states.move(s, tenant_id, "ROLLED_BACK", f"v{version.number} -> v{previous.number}: {reason}",
                states.REVIEWER, actor)  # fmt: skip
    return previous

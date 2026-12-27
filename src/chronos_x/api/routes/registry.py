import uuid
from datetime import UTC, datetime
from typing import Any, Literal

from fastapi import APIRouter, Depends, Header, Request, Response
from pydantic import Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from chronos_x.api.dependencies import RequestBody, db, require, require_recent
from chronos_x.api.submit import enqueue, submitted
from chronos_x.auth.permissions import APPROVE, PAUSE, PROPOSE, READ, TRAIN
from chronos_x.auth.sessions import Principal
from chronos_x.chronos.registry import MODEL_NAMES
from chronos_x.core.config import load_config
from chronos_x.core.errors import ApiError
from chronos_x.db import repositories as repo
from chronos_x.db.models import (
    Approval,
    DriftEvent,
    Identity,
    JanusTransition,
    MetricWindow,
    ModelAlias,
    ModelVersion,
    Run,
    Series,
    Snapshot,
)
from chronos_x.janus import governance, states
from chronos_x.janus.jobs import STRATEGIES, reconcile
from chronos_x.mlops.tracking import set_alias
from chronos_x.observability import metrics
from chronos_x.observability.audit import audit

router = APIRouter(tags=["registry and monitoring"])


def version_out(v: ModelVersion) -> dict[str, Any]:
    return {"id": str(v.id), "number": v.number, "model": v.model, "strategy": v.strategy, "state": v.state,
            "artifact_digest": v.artifact_digest, "evidence": v.evidence, "evidence_digest": v.evidence_digest,
            "trained_through": v.trained_through, "run_id": str(v.run_id), "snapshot_id": str(v.snapshot_id),
            "mlflow_run_id": v.mlflow_run_id, "created_by": str(v.created_by), "created_at": v.created_at}  # fmt: skip


def _approval_out(a: Approval, names: dict[uuid.UUID, str]) -> dict[str, Any]:
    state = "EXPIRED" if a.decision == "PENDING" and a.expires_at <= datetime.now(UTC) else a.decision  # fmt: skip
    return {"id": str(a.id), "version_id": str(a.version_id), "decision": state,
            "artifact_digest": a.artifact_digest, "evidence_digest": a.evidence_digest,
            "protocol_digest": a.protocol_digest, "requested_by": names.get(a.requested_by),
            "decided_by": names.get(a.decided_by) if a.decided_by else None, "reason": a.reason,
            "expires_at": a.expires_at, "decided_at": a.decided_at, "created_at": a.created_at}  # fmt: skip


def _names(s: Session) -> dict[uuid.UUID, str]:
    return {i: n for i, n in s.execute(select(Identity.id, Identity.display_name))}


class TrainIn(RequestBody):
    snapshot_id: uuid.UUID
    model: str = "lightgbm"
    strategy: Literal["scheduled", "expanding", "recent", "replay"] = "expanding"
    budget: Literal["smoke", "local"] = "local"
    seed: int = Field(default=42, ge=0, le=2**31 - 1)


def _train(body: TrainIn, shadow: bool, request: Request, response: Response, key: str, p: Principal,
           s: Session) -> dict[str, Any]:  # fmt: skip
    if body.model not in MODEL_NAMES:
        raise ApiError(422, "validation", "unknown model", field_errors={"model": f"one of {', '.join(MODEL_NAMES)}"})  # fmt: skip
    snap = repo.get_owned(s, Snapshot, p.tenant_id, body.snapshot_id, "snapshot")
    params = body.model_dump(mode="json") | {"snapshot_id": str(snap.id), "shadow": shadow}
    prior = s.scalar(select(Run.id).where(Run.tenant_id == p.tenant_id, Run.idempotency_key == key))
    if shadow and prior is None:
        reconcile(s, p.tenant_id)
        state = states.current(s, p.tenant_id, lock=True)
        if state.retrains_used >= load_config("drift")["max_retrains"]:
            raise ApiError(429, "retrain_budget", "the retraining budget of this workspace is used up")  # fmt: skip
        states.move(s, p.tenant_id, "TRAINING", f"{body.strategy} challenger {body.model} requested",
                    states.ENGINEER, p.identity_id)  # fmt: skip
        state.retrains_used += 1
    kind = "challenger" if shadow else "training"
    run, _ = enqueue(s, p, request, response, kind, params, key)
    return submitted(run, request)


@router.post("/training", status_code=202)
def training(body: TrainIn, request: Request, response: Response,
             idempotency_key: str = Header(min_length=8, max_length=128),
             p: Principal = Depends(require(TRAIN)), s: Session = Depends(db, scope="function")) -> dict[str, Any]:  # fmt: skip
    """Train and register a candidate without shadow evidence; it cannot be proposed as it is."""
    return _train(body, False, request, response, idempotency_key, p, s)


@router.post("/challengers", status_code=202)
def challengers(body: TrainIn, request: Request, response: Response,
                idempotency_key: str = Header(min_length=8, max_length=128),
                p: Principal = Depends(require(TRAIN)), s: Session = Depends(db, scope="function")) -> dict[str, Any]:  # fmt: skip
    """Train on data ending before the shadow window and compare with the champion inside it."""
    return _train(body, True, request, response, idempotency_key, p, s)


@router.get("/models")
def list_models(p: Principal = Depends(require(READ)), s: Session = Depends(db, scope="function")) -> dict[str, Any]:  # fmt: skip
    rows = s.scalars(select(ModelVersion).where(ModelVersion.tenant_id == p.tenant_id)
                     .order_by(ModelVersion.number.desc()).limit(100)).all()  # fmt: skip
    alias = s.get(ModelAlias, (p.tenant_id, "champion"))
    names = _names(s)
    approvals = s.scalars(select(Approval).where(Approval.tenant_id == p.tenant_id)
                          .order_by(Approval.created_at.desc()).limit(100))  # fmt: skip
    return {"champion_id": str(alias.version_id) if alias else None,
            "previous_id": str(alias.previous_id) if alias and alias.previous_id else None,
            "items": [version_out(v) | {"created_by": names.get(v.created_by)} for v in rows],
            "approvals": [_approval_out(a, names) for a in approvals],
            "rules": load_config("promotion"), "strategies": STRATEGIES, "families": MODEL_NAMES}  # fmt: skip


@router.post("/models/{version_id}/propose", status_code=201)
def propose(version_id: str, p: Principal = Depends(require(PROPOSE)),
            s: Session = Depends(db, scope="function")) -> dict[str, Any]:  # fmt: skip
    v = repo.get_owned(s, ModelVersion, p.tenant_id, version_id, "model version")
    a = governance.propose(s, p.tenant_id, v, p.identity_id)
    audit(s, "model_propose", "success", tenant_id=p.tenant_id, actor_id=p.identity_id,
          object_type="model_version", object_id=v.id, digest=v.artifact_digest)  # fmt: skip
    s.refresh(a)
    return _approval_out(a, _names(s))


class DecisionIn(RequestBody):
    approval_id: uuid.UUID
    decision: Literal["approve", "reject"]
    artifact_digest: str = Field(min_length=64, max_length=64)
    evidence_digest: str = Field(min_length=64, max_length=64)
    reason: str = Field(min_length=3, max_length=500)


@router.post("/approvals")
def decide(body: DecisionIn, p: Principal = Depends(require_recent(APPROVE)),
           s: Session = Depends(db, scope="function")) -> dict[str, Any]:  # fmt: skip
    """The reviewer echoes the digests they reviewed; anything that changed since is refused."""
    a, v, outcome = governance.decide(s, p.tenant_id, body.approval_id, p.identity_id,
                                      body.decision == "approve", body.artifact_digest,
                                      body.evidence_digest, body.reason)  # fmt: skip
    audit(s, "model_" + body.decision, outcome, tenant_id=p.tenant_id, actor_id=p.identity_id,
          object_type="model_version", object_id=v.id, digest=v.artifact_digest)  # fmt: skip
    metrics.ALIAS.labels(outcome).inc()
    s.flush()
    if outcome == "promoted":
        set_alias(p.tenant_slug, "champion", v.mlflow_run_id)
    return {"outcome": outcome, "version": version_out(v), "approval": _approval_out(a, _names(s)),
            "adaptation_state": states.current(s, p.tenant_id).state}  # fmt: skip


class ReasonIn(RequestBody):
    reason: str = Field(min_length=3, max_length=500)


@router.post("/models/{version_id}/rollback")
def rollback(version_id: str, body: ReasonIn, p: Principal = Depends(require_recent(APPROVE)),
             s: Session = Depends(db, scope="function")) -> dict[str, Any]:  # fmt: skip
    v = repo.get_owned(s, ModelVersion, p.tenant_id, version_id, "model version")
    restored = governance.rollback(s, p.tenant_id, v, p.identity_id, body.reason)
    audit(
        s,
        "model_rollback",
        "success",
        tenant_id=p.tenant_id,
        actor_id=p.identity_id,
        object_type="model_version",
        object_id=v.id,
        restored=restored.number,
    )
    metrics.ALIAS.labels("manual_rollback").inc()  # fmt: skip
    s.flush()
    set_alias(p.tenant_slug, "champion", restored.mlflow_run_id)
    return {"champion": version_out(restored), "adaptation_state": states.current(s, p.tenant_id).state}  # fmt: skip


@router.post("/monitoring", status_code=202)
def monitoring(request: Request, response: Response, idempotency_key: str = Header(min_length=8, max_length=128),
               p: Principal = Depends(require(TRAIN)), s: Session = Depends(db, scope="function")) -> dict[str, Any]:  # fmt: skip
    """Join the champion's as-of forecasts to matured labels and update the adaptation state."""
    if s.get(ModelAlias, (p.tenant_id, "champion")) is None:
        raise ApiError(409, "no_champion", "approve a model before monitoring")
    run, _ = enqueue(s, p, request, response, "monitor", {}, idempotency_key)
    return submitted(run, request)


@router.get("/drift")
def drift(p: Principal = Depends(require(READ)), s: Session = Depends(db, scope="function")) -> dict[str, Any]:  # fmt: skip
    t = p.tenant_id
    state = states.current(s, t)
    keys = {i: k for i, k in s.execute(select(Series.id, Series.key).where(Series.tenant_id == t))}
    numbers = {i: n for i, n in s.execute(select(ModelVersion.id, ModelVersion.number).where(ModelVersion.tenant_id == t))}  # fmt: skip
    latest = s.scalar(select(Run).where(Run.tenant_id == t, Run.kind == "monitor", Run.state == "SUCCEEDED")
                      .order_by(Run.finished_at.desc()).limit(1))  # fmt: skip
    events = s.scalars(select(DriftEvent).where(DriftEvent.tenant_id == t).order_by(DriftEvent.id.desc()).limit(100))  # fmt: skip
    moves = s.scalars(select(JanusTransition).where(JanusTransition.tenant_id == t)
                      .order_by(JanusTransition.id.desc()).limit(100))  # fmt: skip
    alias = s.get(ModelAlias, (t, "champion"))
    windows = s.scalars(select(MetricWindow).where(MetricWindow.tenant_id == t, MetricWindow.version_id == alias.version_id)
                        .order_by(MetricWindow.week_ending)).all() if alias else []  # fmt: skip
    return {
        "state": state.state, "monitored_through": state.monitored_through,
        "retrains_used": state.retrains_used, "limits": load_config("drift"),
        "latest": {"run_id": str(latest.id)} | (latest.result or {}) if latest else None,
        "events": [{"id": e.id, "version": numbers.get(e.version_id), "series": keys.get(e.series_id) if e.series_id else None,
                    "detector": e.detector, "kind": e.kind, "period": e.period, "statistic": e.statistic,
                    "threshold": e.threshold} for e in events],
        "transitions": [{"id": m.id, "from": m.from_state, "to": m.to_state, "reason": m.reason,
                         "actor": m.actor, "created_at": m.created_at} for m in moves],
        "windows": [{"series": keys[w.series_id], "week_ending": w.week_ending, "n": w.n, "mase": w.mase,
                     "coverage_80": w.coverage_80, "missing": w.missing} for w in windows],
    }  # fmt: skip


@router.post("/adaptation/{action}")
def adaptation(action: Literal["pause", "resume"], body: ReasonIn, p: Principal = Depends(require(PAUSE)),
               s: Session = Depends(db, scope="function")) -> dict[str, Any]:  # fmt: skip
    row = states.move(s, p.tenant_id, "PAUSED" if action == "pause" else "WATCH", body.reason, p.role,
                      p.identity_id)  # fmt: skip
    audit(s, f"adaptation_{action}", "success", tenant_id=p.tenant_id, actor_id=p.identity_id)
    return {"state": row.state}

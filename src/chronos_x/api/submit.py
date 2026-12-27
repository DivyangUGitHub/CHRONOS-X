"""Idempotent submission of durable jobs, shared by every endpoint that starts work."""

import hashlib
import json
from typing import Any

from fastapi import Request, Response
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from chronos_x.auth.sessions import Principal
from chronos_x.core.config import limit
from chronos_x.core.errors import ApiError
from chronos_x.db.models import Run, RunEvent, Tenant
from chronos_x.observability.audit import audit

ACTIVE = ("QUEUED", "RUNNING", "INTERRUPTED")


def run_out(r: Run) -> dict[str, Any]:
    result = {k: v for k, v in r.result.items() if k != "folds"} if r.result else r.result
    return {"id": str(r.id), "kind": r.kind, "state": r.state, "params": r.params,
            "created_at": r.created_at, "started_at": r.started_at, "finished_at": r.finished_at,
            "attempts": r.attempts, "error": r.error, "result": result,
            "cancel_requested": r.cancel_requested, "status_url": f"/api/v1/runs/{r.id}"}  # fmt: skip


def enqueue(
    s: Session, p: Principal, request: Request, response: Response, kind: str,
    params: dict[str, Any], key: str,
) -> tuple[Run, bool]:  # fmt: skip
    """Returns (run, created). The same key and body give the original run; another body is a 409."""
    digest = hashlib.sha256(json.dumps({"op": kind, "subject": str(p.identity_id), "body": params},
                                       sort_keys=True).encode()).hexdigest()  # fmt: skip
    match = select(Run).where(Run.tenant_id == p.tenant_id, Run.idempotency_key == key)
    prior = s.scalars(match).one_or_none()
    if prior is None:
        tenant = s.get(Tenant, p.tenant_id)
        assert tenant
        active = s.scalar(select(func.count()).select_from(Run)
                          .where(Run.tenant_id == p.tenant_id, Run.state.in_(ACTIVE))) or 0  # fmt: skip
        if active >= (cap := limit(tenant.limits, "active_jobs")):
            raise ApiError(429, "queue_full", f"{active} jobs are active; the limit is {cap}",
                           retryable=True, headers={"retry-after": "30"})  # fmt: skip
        run = Run(tenant_id=p.tenant_id, kind=kind, params=params, idempotency_key=key,
                  request_digest=digest, created_by=p.identity_id)  # fmt: skip
        try:
            with s.begin_nested():
                s.add(run)
                s.flush()
                s.add(RunEvent(tenant_id=p.tenant_id, run_id=run.id, type="queued", message="run queued"))  # fmt: skip
            audit(s, f"{kind}_submit", "accepted", tenant_id=p.tenant_id, actor_id=p.identity_id,
                  object_type="run", object_id=run.id)  # fmt: skip
            return run, True
        except IntegrityError:  # a concurrent request with the same key won
            prior = s.scalars(match).one()
    if prior.request_digest != digest:
        raise ApiError(409, "idempotency_conflict", "this Idempotency-Key was used with a different request")  # fmt: skip
    response.status_code = 200
    return prior, False


def submitted(run: Run, request: Request) -> dict[str, Any]:
    return run_out(run) | {"trace_id": request.state.trace_id}

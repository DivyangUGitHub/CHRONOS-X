import uuid
from datetime import date
from typing import Any, Literal

import numpy as np
from fastapi import APIRouter, Depends, Header, Request, Response
from pydantic import Field, model_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from chronos_x.api.dependencies import RequestBody, db, require
from chronos_x.api.submit import enqueue, submitted
from chronos_x.auth.permissions import DECIDE, FORECAST, READ, SIMULATE
from chronos_x.auth.sessions import Principal
from chronos_x.core.config import limit
from chronos_x.core.errors import ApiError
from chronos_x.db import repositories as repo
from chronos_x.db.models import Plan, Run, Scenario, Series, Snapshot, Tenant
from chronos_x.observability import metrics
from chronos_x.observability.audit import audit
from chronos_x.oracle.allocation import Problem, allocate, scenario_losses, violations
from chronos_x.oracle.experiments import Design
from chronos_x.oracle.joint import hierarchy, joint_paths
from chronos_x.oracle.newsvendor import decide
from chronos_x.oracle.simulator import realize
from chronos_x.worker.dispatch import MODELS

router = APIRouter(tags=["decision laboratory"])


class SiteRule(RequestBody):
    """Optional rules for one site; omitted values mean no restriction."""

    min_qty: int = Field(default=0, ge=0, le=100_000)
    max_qty: int = Field(default=100_000, ge=0, le=100_000)
    package: int = Field(default=1, ge=1, le=1000)
    unit_cost: int = Field(default=0, ge=0, le=1_000_000)


class ScenarioIn(RequestBody):
    run_id: uuid.UUID
    model: str = Field(max_length=48)
    target_date: date
    shortage_cost: int = Field(gt=0, le=1_000_000)
    excess_cost: int = Field(gt=0, le=1_000_000)
    capacity: int | None = Field(default=None, ge=0, le=1_000_000)
    budget: int | None = Field(default=None, ge=0, le=10**10)
    min_fill: float | None = Field(default=None, ge=0, lt=1)
    risk: float = Field(default=0, ge=0, le=10)
    demand_change: float = Field(
        default=0, ge=-0.9, le=5, description="what-if shift of all demand"
    )
    sites: dict[str, SiteRule] = Field(default_factory=dict, max_length=50)


@router.post("/scenarios", status_code=201)
def scenario(body: ScenarioIn, p: Principal = Depends(require(DECIDE)),
             s: Session = Depends(db, scope="function")) -> dict[str, Any]:  # fmt: skip
    """What-if allocation across all sites of a run, on joint demand paths."""
    run = repo.get_owned(s, Run, p.tenant_id, body.run_id, "run")
    if run.state != "SUCCEEDED" or run.kind != "forecast":
        raise ApiError(409, "not_ready", "scenarios need a succeeded forecast run")
    tenant = s.get(Tenant, p.tenant_id)
    assert tenant
    n = limit(tenant.limits, "scenario_paths")
    series, dates, _, _, paths = joint_paths(s, p.tenant_id, run, body.model, n)
    if body.target_date not in dates:
        raise ApiError(422, "no_forecast", "target date is outside this run's horizon")
    if unknown := set(body.sites) - {x.key for x in series}:
        raise ApiError(422, "validation", f"unknown sites {sorted(unknown)}")
    day = paths[:, :, dates.index(body.target_date)]
    rules = [body.sites.get(x.key, SiteRule()) for x in series]
    k = len(series)

    def problem(shift: float) -> Problem:
        return Problem(
            np.round(day * (1 + shift)).astype(int), (body.shortage_cost,) * k, (body.excess_cost,) * k,
            body.capacity, tuple(r.max_qty for r in rules), tuple(r.min_qty for r in rules),
            tuple(r.package for r in rules), tuple(r.unit_cost for r in rules) if body.budget is not None else None,
            body.budget, body.min_fill, body.risk)  # fmt: skip

    prob = problem(body.demand_change)
    a = allocate(prob)
    base = allocate(problem(0)) if body.demand_change else a
    metrics.SOLVER.labels(a.status).inc()
    alone = np.array([decide(prob.demand[:, i], None, body.shortage_cost, body.excess_cost).quantity for i in range(k)])  # fmt: skip
    result = {
        "status": a.status, "source": a.source, "reasons": a.reasons, "expected_loss": a.expected_loss,
        "cvar_90": a.cvar, "objective": a.objective, "bound": a.bound, "gap": a.gap, "scenarios": n,
        "sites": [{"key": x.key, "quantity": a.quantities[i] if a.quantities else None,
                   "baseline_quantity": base.quantities[i] if base.quantities else None,
                   "unconstrained_quantity": int(alone[i]),
                   "demand_p10": float(np.quantile(prob.demand[:, i], 0.1)),
                   "demand_p50": float(np.median(prob.demand[:, i])),
                   "demand_p90": float(np.quantile(prob.demand[:, i], 0.9))} for i, x in enumerate(series)],
        "unconstrained": {"total": int(alone.sum()), "expected_loss": round(float(scenario_losses(prob, alone).mean()), 1),
                          "breaks": violations(prob, alone)},
        "label": "what-if on forecast scenarios; not an observed or randomized effect",
        "assumptions": ["equally likely joint paths from the frozen snapshot",
                        "quantities, demand and costs are integers; objective weights are scaled exactly",
                        "solver limit 5 s; the gap is reported when optimality is not proven"],
    }  # fmt: skip
    row = Scenario(tenant_id=p.tenant_id, run_id=run.id, request=body.model_dump(mode="json"),
                   result=result, created_by=p.identity_id)  # fmt: skip
    s.add(row)
    s.flush()
    audit(s, "scenario_create", a.status.lower(), tenant_id=p.tenant_id, actor_id=p.identity_id,
          object_type="scenario", object_id=row.id)  # fmt: skip
    return {"id": str(row.id)} | result


@router.get("/scenarios")
def scenarios(p: Principal = Depends(require(READ)), s: Session = Depends(db, scope="function")) -> list[dict[str, Any]]:  # fmt: skip
    rows = s.scalars(select(Scenario).where(Scenario.tenant_id == p.tenant_id)
                     .order_by(Scenario.created_at.desc()).limit(50))  # fmt: skip
    return [{"id": str(r.id), "created_at": r.created_at, "request": r.request, "result": r.result} for r in rows]  # fmt: skip


@router.get("/forecasts/{run_id}/hierarchy")
def run_hierarchy(run_id: str, model: str, p: Principal = Depends(require(READ)),
                  s: Session = Depends(db, scope="function")) -> dict[str, Any]:  # fmt: skip
    run = repo.get_owned(s, Run, p.tenant_id, run_id, "run")
    if run.state != "SUCCEEDED" or run.kind != "forecast":
        raise ApiError(409, "not_ready", "the hierarchy needs a succeeded forecast run")
    return hierarchy(s, p.tenant_id, run, model)


class PolicyIn(RequestBody):
    snapshot_id: uuid.UUID
    models: list[str] = Field(
        default=["seasonal_naive", "gbt_quantile"], min_length=1, max_length=5
    )
    backtest_origins: int = Field(default=6, ge=2, le=12)
    shortage_cost: int = Field(default=600, gt=0, le=1_000_000)
    excess_cost: int = Field(default=250, gt=0, le=1_000_000)
    capacity: int | None = Field(default=None, ge=1, le=1_000_000)
    seed: int = Field(default=42, ge=0, le=2**31 - 1)


@router.post("/policy-comparisons", status_code=202)
def policies(body: PolicyIn, request: Request, response: Response,
             idempotency_key: str = Header(min_length=8, max_length=128),
             p: Principal = Depends(require(FORECAST)), s: Session = Depends(db, scope="function")) -> dict[str, Any]:  # fmt: skip
    if unknown := set(body.models) - set(MODELS):
        raise ApiError(422, "validation", f"unknown models {sorted(unknown)}")
    snap = repo.get_owned(s, Snapshot, p.tenant_id, body.snapshot_id, "snapshot")
    params = body.model_dump(mode="json") | {"snapshot_id": str(snap.id)}
    run, _ = enqueue(s, p, request, response, "policy", params, idempotency_key)
    return submitted(run, request)


Policy = Literal["fixed_rule", "median", "cost_aware"]


class ExperimentIn(RequestBody):
    """The complete design. It is stored before any outcome is simulated and cannot be edited."""

    hypothesis: str = Field(min_length=10, max_length=500)
    control_policy: Policy = "median"
    treatment_policy: Policy = "cost_aware"
    cluster_sd: float = Field(default=1500, gt=0, le=1e7)
    mde: float = Field(default=900, gt=0, le=1e7)
    alpha: float = Field(default=0.05, ge=0.001, le=0.2)
    power: float = Field(default=0.8, ge=0.5, le=0.99)
    days: int = Field(default=28, ge=7, le=90)
    shortage_cost: int = Field(default=600, gt=0, le=1_000_000)
    excess_cost: int = Field(default=250, gt=0, le=1_000_000)
    seed: int = Field(default=42, ge=0, le=2**31 - 1)
    broken_assignment: float = Field(default=0, ge=0, le=0.9, description="fault injection")

    @model_validator(mode="after")
    def _bounded(self) -> "ExperimentIn":
        if self.cluster_sd / self.mde > 6:
            raise ValueError("this effect needs more than the simulated cluster budget allows")
        return self


@router.post("/experiments", status_code=202)
def experiments(body: ExperimentIn, request: Request, response: Response,
                idempotency_key: str = Header(min_length=8, max_length=128),
                p: Principal = Depends(require(SIMULATE)), s: Session = Depends(db, scope="function")) -> dict[str, Any]:  # fmt: skip
    design = body.model_dump(exclude={"hypothesis"})
    Design(**design)
    run, _ = enqueue(s, p, request, response, "experiment",
                     {"hypothesis": body.hypothesis, "design": design}, idempotency_key)  # fmt: skip
    return submitted(run, request)


@router.get("/experiments/{run_id}/results")
def experiment_results(run_id: str, p: Principal = Depends(require(READ)),
                       s: Session = Depends(db, scope="function")) -> dict[str, Any]:  # fmt: skip
    run = repo.get_owned(s, Run, p.tenant_id, run_id, "experiment")
    if run.kind != "experiment":
        raise ApiError(404, "not_found", "experiment not found")
    if run.state != "SUCCEEDED":
        raise ApiError(409, "not_ready", f"experiment is {run.state}")
    return {"id": str(run.id), "hypothesis": run.params["hypothesis"], "design_digest": run.request_digest,
            "registered_at": run.created_at, "analysed_at": run.finished_at} | (run.result or {})  # fmt: skip


class OutcomeIn(RequestBody):
    plan_id: uuid.UUID
    demand: int = Field(ge=0, le=1_000_000)


@router.post("/outcomes", status_code=201)
def outcome(body: OutcomeIn, p: Principal = Depends(require(DECIDE)),
            s: Session = Depends(db, scope="function")) -> dict[str, Any]:  # fmt: skip
    """Record demand for a plan whose day has passed. Simulated plans mature with the clock instead."""
    plan = repo.get_owned(s, Plan, p.tenant_id, body.plan_id, "plan")
    tenant, ser = s.get(Tenant, p.tenant_id), s.get(Series, plan.series_id)
    assert tenant and ser
    if tenant.simulation:
        raise ApiError(409, "simulation_owns_outcomes", "advance the simulated day to mature this plan")  # fmt: skip
    if plan.realized_at:
        raise ApiError(409, "already_recorded", "this plan already has an outcome")
    if tenant.sim_date is None or plan.target_date > tenant.sim_date:
        raise ApiError(409, "not_mature", "the target day has not finished")
    realize(plan, body.demand)
    audit(s, "outcome_record", "success", tenant_id=p.tenant_id, actor_id=p.identity_id,
          object_type="plan", object_id=plan.id)  # fmt: skip
    return {"plan_id": str(plan.id), "series_key": ser.key, "waste": plan.waste, "shortage": plan.shortage,
            "loss": plan.realized_loss}  # fmt: skip

import uuid
from datetime import date
from typing import Any

import numpy as np
from fastapi import APIRouter, Depends
from pydantic import Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from chronos_x.api.dependencies import RequestBody, db, require
from chronos_x.auth.permissions import DECIDE, READ, SIMULATE
from chronos_x.auth.sessions import Principal
from chronos_x.core.errors import ApiError
from chronos_x.db import repositories as repo
from chronos_x.db.models import Forecast, Plan, Run, Series, Tenant
from chronos_x.observability.audit import audit
from chronos_x.oracle import simulator
from chronos_x.oracle.newsvendor import DISTRIBUTION_METHOD, decide, scenarios_from_quantiles

router = APIRouter(tags=["decisions"])


class PlanIn(RequestBody):
    run_id: uuid.UUID
    series_id: uuid.UUID
    model: str
    target_date: date
    shortage_cost: int = Field(
        gt=0, le=1_000_000, description="minor currency units per portion short"
    )
    excess_cost: int = Field(
        gt=0, le=1_000_000, description="minor currency units per portion wasted"
    )
    capacity: int | None = Field(default=None, ge=0, le=100_000)
    chosen_qty: int | None = Field(default=None, ge=0, le=100_000)


def _analyse(s: Session, p: Principal, body: PlanIn) -> tuple[Run, Series, dict[str, Any]]:
    run = repo.get_owned(s, Run, p.tenant_id, body.run_id, "run")
    ser = repo.get_owned(s, Series, p.tenant_id, body.series_id, "series")
    if run.state != "SUCCEEDED" or run.kind != "forecast":
        raise ApiError(409, "not_ready", "plans need a succeeded forecast run")
    tenant = s.get(Tenant, p.tenant_id)
    assert tenant and tenant.sim_date
    if body.target_date <= tenant.sim_date:
        raise ApiError(422, "past_target", "target date has already started; plan a future date",
                       field_errors={"target_date": f"must be after {tenant.sim_date}"})  # fmt: skip
    rows = s.scalars(select(Forecast).where(Forecast.tenant_id == p.tenant_id, Forecast.run_id == run.id,
                                            Forecast.series_id == ser.id, Forecast.model == body.model,
                                            Forecast.target_date == body.target_date)
                     .order_by(Forecast.quantile)).all()  # fmt: skip
    if not rows:
        raise ApiError(
            422, "no_forecast", "this run has no forecast for that series, model and date"
        )
    levels = tuple(r.quantile for r in rows)
    values = np.array([r.value for r in rows])
    demand = scenarios_from_quantiles(levels, values)
    d = decide(demand, None, body.shortage_cost, body.excess_cost, body.capacity)
    median = int(round(values[levels.index(0.5)]))
    chosen = d.quantity if body.chosen_qty is None else body.chosen_qty
    el = dict(d.curve)
    alternatives = [{"policy": "cost_aware", "qty": d.quantity},
                    {"policy": "median_forecast", "qty": min(median, body.capacity) if body.capacity is not None else median}]  # fmt: skip
    if chosen != d.quantity:
        alternatives.append({"policy": "analyst_override", "qty": chosen})
    for a in alternatives:
        a["expected_loss"] = round(el.get(a["qty"], float("nan")), 2) if a["qty"] in el else None
    curve = d.curve if len(d.curve) <= 400 else d.curve[:: len(d.curve) // 400 + 1]
    return run, ser, {
        "critical_ratio": d.critical_ratio, "recommended_qty": d.quantity,
        "unconstrained_qty": d.unconstrained_quantity, "capacity_binding": d.capacity_binding,
        "expected_loss": round(d.expected_loss, 2), "chosen_qty": chosen,
        "chosen_expected_loss": round(el[chosen], 2) if chosen in el else None,
        "distribution": {"method": DISTRIBUTION_METHOD, "levels": list(levels), "values": values.round(3).tolist()},
        "alternatives": alternatives, "curve": [[q, round(v, 2)] for q, v in curve],
        "forecast_origin": (run.result or {}).get("origin"), "stale": (run.result or {}).get("origin") != tenant.sim_date.isoformat(),
        "units": {"quantity": ser.unit, "cost": "minor currency units"},
    }  # fmt: skip


def _plan_out(pl: Plan, key: str) -> dict[str, Any]:
    return {"id": str(pl.id), "series_key": key, "series_id": str(pl.series_id), "model": pl.model,
            "run_id": str(pl.run_id), "target_date": pl.target_date, "shortage_cost": pl.shortage_cost,
            "excess_cost": pl.excess_cost, "capacity": pl.capacity, "critical_ratio": pl.critical_ratio,
            "recommended_qty": pl.recommended_qty, "chosen_qty": pl.chosen_qty,
            "expected_loss": pl.expected_loss, "created_at": pl.created_at,
            "outcome": None if pl.realized_at is None else {
                "demand": pl.realized_demand, "waste": pl.waste, "shortage": pl.shortage,
                "loss": pl.realized_loss, "realized_at": pl.realized_at, "simulated": True}}  # fmt: skip


@router.post("/plans/preview")
def preview(
    body: PlanIn, p: Principal = Depends(require(READ)), s: Session = Depends(db, scope="function")
) -> dict[str, Any]:
    """What-if analysis: nothing is persisted."""
    return _analyse(s, p, body)[2]


@router.post("/plans", status_code=201)
def create_plan(
    body: PlanIn,
    p: Principal = Depends(require(DECIDE)),
    s: Session = Depends(db, scope="function"),
) -> dict[str, Any]:
    run, ser, a = _analyse(s, p, body)
    pl = Plan(tenant_id=p.tenant_id, run_id=run.id, series_id=ser.id, model=body.model,
              target_date=body.target_date, shortage_cost=body.shortage_cost, excess_cost=body.excess_cost,
              capacity=body.capacity, critical_ratio=a["critical_ratio"], recommended_qty=a["recommended_qty"],
              chosen_qty=a["chosen_qty"], expected_loss=a["chosen_expected_loss"] or a["expected_loss"],
              explain=a, created_by=p.identity_id)  # fmt: skip
    s.add(pl)
    s.flush()
    audit(s, "plan_create", "success", tenant_id=p.tenant_id, actor_id=p.identity_id, object_type="plan",
          object_id=pl.id, qty=pl.chosen_qty)  # fmt: skip
    s.refresh(pl)
    return _plan_out(pl, ser.key)


@router.get("/plans")
def list_plans(
    p: Principal = Depends(require(READ)), s: Session = Depends(db, scope="function")
) -> list[dict[str, Any]]:
    keys = {x.id: x.key for x in s.scalars(select(Series).where(Series.tenant_id == p.tenant_id))}
    rows = s.scalars(
        select(Plan)
        .where(Plan.tenant_id == p.tenant_id)
        .order_by(Plan.created_at.desc())
        .limit(100)
    )
    return [_plan_out(pl, keys[pl.series_id]) for pl in rows]


@router.get("/plans/{plan_id}/explain")
def explain(
    plan_id: str, p: Principal = Depends(require(READ)), s: Session = Depends(db, scope="function")
) -> dict[str, Any]:
    pl = repo.get_owned(s, Plan, p.tenant_id, plan_id, "plan")
    ser = s.get(Series, pl.series_id)
    assert ser
    return _plan_out(pl, ser.key) | {"explain": pl.explain}


@router.post("/simulation/advance")
def advance(
    p: Principal = Depends(require(SIMULATE)), s: Session = Depends(db, scope="function")
) -> dict[str, Any]:
    tenant, realized = simulator.advance(s, p.tenant_id)
    audit(s, "simulation_advance", "success", tenant_id=p.tenant_id, actor_id=p.identity_id,
          sim_date=tenant.sim_date.isoformat() if tenant.sim_date else None, realized=len(realized))  # fmt: skip
    keys = {x.id: x.key for x in s.scalars(select(Series).where(Series.tenant_id == p.tenant_id))}
    return {"sim_date": tenant.sim_date, "cutoff": repo.workspace_cutoff(tenant),
            "realized": [_plan_out(pl, keys[pl.series_id]) for pl in realized]}  # fmt: skip

"""SIMULATION clock. Advancing a day realizes plans for elapsed dates against hidden latent
demand (sim_truth). Truth is read here only; it never feeds features or snapshots."""

from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from chronos_x.core.errors import ApiError
from chronos_x.db.models import Plan, SimTruth, Tenant
from chronos_x.oracle.newsvendor import loss


def realize(plan: Plan, demand: int) -> None:
    plan.realized_demand = demand
    plan.waste = max(plan.chosen_qty - demand, 0)
    plan.shortage = max(demand - plan.chosen_qty, 0)
    plan.realized_loss = plan.shortage_cost * plan.shortage + plan.excess_cost * plan.waste
    plan.realized_at = datetime.now(UTC)
    alts: list[dict[str, Any]] = plan.explain.get("alternatives", [])
    plan.explain = plan.explain | {"realized_alternatives": [
        a | {"abs_error": abs(a["qty"] - demand),
             "loss": loss(a["qty"], demand, plan.shortage_cost, plan.excess_cost)} for a in alts]}  # fmt: skip


def advance(s: Session, tenant_id: Any, days: int = 1) -> tuple[Tenant, list[Plan]]:
    tenant = s.scalar(select(Tenant).where(Tenant.id == tenant_id).with_for_update())
    assert tenant
    if not tenant.simulation or tenant.sim_date is None:
        raise ApiError(
            409, "not_simulation", "only simulation workspaces have an advanceable clock"
        )
    last = s.scalar(select(func.max(SimTruth.period)).where(SimTruth.tenant_id == tenant_id))
    if last is None or tenant.sim_date + timedelta(days) > last:
        raise ApiError(409, "end_of_simulation", "no simulated demand beyond this date")
    tenant.sim_date += timedelta(days)
    pending = s.scalars(select(Plan).where(Plan.tenant_id == tenant_id, Plan.realized_at.is_(None),
                                           Plan.target_date <= tenant.sim_date)).all()  # fmt: skip
    for p in pending:
        truth = s.get(SimTruth, (p.series_id, p.target_date))
        if truth is not None and truth.tenant_id == tenant_id:
            realize(p, truth.latent_demand)
    return tenant, list(pending)

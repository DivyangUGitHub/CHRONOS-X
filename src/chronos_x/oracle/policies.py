"""Preparation policies compared on identical held-out demand. SIMULATION: scored on latent demand.

Forecast model and policy are crossed so their effects can be separated. All policies face the same
site limits and shared capacity; quantities beyond it are scaled down proportionally, except for the
constrained stochastic policy, which optimises the split.
"""

from dataclasses import dataclass, field

import numpy as np

from chronos_x.oracle.allocation import Problem, allocate, integer_quantity
from chronos_x.oracle.newsvendor import decide, scenarios_from_quantiles

FORECAST_POLICIES = ("median", "cost_aware", "constrained_stochastic")
REFERENCE_POLICIES = ("fixed_rule", "naive_point")


@dataclass
class Case:
    """One decision day for all sites."""

    demand: np.ndarray  # realized latent demand (sites,)
    fixed: np.ndarray  # trailing same-weekday mean plus 10%
    naive: np.ndarray  # last visible same-weekday value
    quantiles: dict[str, np.ndarray]  # model -> (sites, levels)
    paths: dict[str, np.ndarray]  # model -> joint integer scenarios (n, sites)


@dataclass
class Tally:
    loss: list[float] = field(default_factory=list)
    waste: int = 0
    shortage: int = 0
    demand: int = 0
    reduced: int = 0
    failures: int = 0
    regret: list[float] = field(default_factory=list)


def _fit(q: np.ndarray, capacity: int | None) -> tuple[np.ndarray, bool]:
    if capacity is None or q.sum() <= capacity:
        return q, False
    return np.floor(q * capacity / q.sum()).astype(int), True


def compare(
    cases: list[Case], levels: tuple[float, ...], shortage: int, excess: int, capacity: int | None
) -> list[dict[str, object]]:
    tallies: dict[tuple[str, str], Tally] = {}
    for c in cases:
        n = len(c.demand)
        cu, co = (shortage,) * n, (excess,) * n
        best = allocate(Problem(c.demand[None, :].astype(int), cu, co, capacity))
        assert best.expected_loss is not None  # only an upper capacity: always feasible
        plans: dict[tuple[str, str], np.ndarray | None] = {
            ("none", "fixed_rule"): np.array([integer_quantity(x) for x in c.fixed]),
            ("seasonal_naive", "naive_point"): np.array([integer_quantity(x) for x in c.naive]),
        }
        for model, q in c.quantiles.items():
            mid = levels.index(0.5)
            plans[model, "median"] = np.array([integer_quantity(x) for x in q[:, mid]])
            plans[model, "cost_aware"] = np.array(
                [decide(scenarios_from_quantiles(levels, row), None, shortage, excess).quantity
                 for row in q])  # fmt: skip
            a = allocate(Problem(c.paths[model].astype(int), cu, co, capacity), seconds=3.0)
            plans[model, "constrained_stochastic"] = (
                None if a.quantities is None else np.array(a.quantities)
            )
        for key, plan in plans.items():
            t = tallies.setdefault(key, Tally())
            if plan is None:
                t.failures += 1
                continue
            plan, cut = _fit(plan, capacity)
            waste = int(np.maximum(plan - c.demand, 0).sum())
            short = int(np.maximum(c.demand - plan, 0).sum())
            loss = shortage * short + excess * waste
            t.loss.append(loss)
            t.regret.append(loss - best.expected_loss)
            t.waste += waste
            t.shortage += short
            t.demand += int(c.demand.sum())
            t.reduced += cut
    return [
        {"model": m, "policy": pol, "days": len(t.loss), "mean_loss": round(float(np.mean(t.loss)), 1),
         "waste": t.waste, "shortage": t.shortage,
         "fill_rate": round(1 - t.shortage / t.demand, 4) if t.demand else None,
         "scaled_to_capacity": t.reduced, "solver_failures": t.failures,
         "mean_regret": round(float(np.mean(t.regret)), 1), "daily_loss": t.loss}
        for (m, pol), t in tallies.items() if t.loss
    ]  # fmt: skip

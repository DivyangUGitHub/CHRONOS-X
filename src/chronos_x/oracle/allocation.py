"""Multi-site preparation under shared constraints, solved with CP-SAT over joint demand scenarios.

    minimise   mean_s L_s  +  risk * CVaR_beta(L)
    L_s = sum_i  shortage_cost_i * short_is + excess_cost_i * waste_is

All quantities, demands and costs are integers. The objective is multiplied by (scenarios * tail count
* 100) so that probabilities and the risk weight stay integral; reported losses are divided back, so no
rounding enters the optimum. Scenarios are equally likely.
"""

import math
from dataclasses import dataclass, field, replace

import numpy as np


@dataclass(frozen=True)
class Problem:
    demand: np.ndarray  # (scenarios, sites), integers
    shortage: tuple[int, ...]
    excess: tuple[int, ...]
    capacity: int | None = None  # shared kitchen units
    site_max: tuple[int, ...] | None = None
    min_qty: tuple[int, ...] | None = None
    package: tuple[int, ...] | None = None  # quantities come in multiples
    unit_cost: tuple[int, ...] | None = None
    budget: int | None = None
    min_fill: float | None = None  # expected share of each site's demand that is served
    risk: float = 0.0
    beta: float = 0.9

    def __post_init__(self) -> None:
        n = self.demand.shape[1]
        for name in ("shortage", "excess", "site_max", "min_qty", "package", "unit_cost"):
            v = getattr(self, name)
            if v is not None and len(v) != n:
                raise ValueError(f"{name} needs one value per site")
        if min(self.shortage + self.excess) <= 0:
            raise ValueError("costs must be positive")
        if self.package and min(self.package) < 1:
            raise ValueError("package sizes must be at least 1")
        if self.budget is not None and self.unit_cost is None:
            raise ValueError("a budget needs unit costs")
        if (self.demand < 0).any():
            raise ValueError("demand must be non-negative")

    @property
    def sites(self) -> int:
        return self.demand.shape[1]

    @property
    def tail(self) -> int:
        return max(1, round((1 - self.beta) * len(self.demand)))


@dataclass(frozen=True)
class Allocation:
    status: str  # OPTIMAL | FEASIBLE (time limit, bound known) | INFEASIBLE | TIMEOUT
    quantities: tuple[int, ...] | None = None
    expected_loss: float | None = None
    cvar: float | None = None
    objective: float | None = None
    bound: float | None = None
    gap: float | None = None
    source: str = "cp-sat"
    reasons: list[str] = field(default_factory=list)


def scenario_losses(p: Problem, q: np.ndarray) -> np.ndarray:
    d = p.demand
    return np.maximum(d - q, 0) @ np.array(p.shortage) + np.maximum(q - d, 0) @ np.array(p.excess)


def score(p: Problem, q: np.ndarray) -> tuple[float, float, float]:
    """(expected loss, CVaR, objective) evaluated directly, without the solver."""
    losses = np.sort(scenario_losses(p, q))
    mean, cvar = float(losses.mean()), float(losses[-p.tail :].mean())
    return mean, cvar, mean + p.risk * cvar


def violations(p: Problem, q: np.ndarray) -> list[str]:
    """Hard constraints broken by a plan. Used to check every plan, whatever produced it."""
    out = []
    if (q < 0).any():
        out.append("negative quantity")
    if p.capacity is not None and q.sum() > p.capacity:
        out.append(f"total {int(q.sum())} exceeds shared capacity {p.capacity}")
    if p.site_max is not None and (q > np.array(p.site_max)).any():
        out.append("a site exceeds its own limit")
    if p.min_qty is not None and (q < np.array(p.min_qty)).any():
        out.append("a site is below its minimum quantity")
    if p.package is not None and (q % np.array(p.package)).any():
        out.append("a quantity is not a multiple of its package size")
    if p.budget is not None and int(q @ np.array(p.unit_cost)) > p.budget:
        out.append(f"cost exceeds budget {p.budget}")
    if p.min_fill is not None:
        short = np.maximum(p.demand - q, 0).sum(axis=0)
        if (short > _allowed_shortage(p)).any():
            out.append(f"expected fill rate below {p.min_fill:.0%} at a site")
    return out


def _allowed_shortage(p: Problem) -> np.ndarray:
    assert p.min_fill is not None
    return np.floor((1 - p.min_fill) * p.demand.sum(axis=0) + 1e-9)


def _solve(p: Problem, seconds: float, feasibility_only: bool = False) -> Allocation:
    from ortools.sat.python import cp_model

    m = cp_model.CpModel()
    d = p.demand.astype(int)
    n_s, n = d.shape
    q, tops = [], []
    for i in range(n):
        pack = p.package[i] if p.package else 1
        top = int(d[:, i].max())
        if p.min_qty:
            top = max(top, p.min_qty[i])
        if p.site_max:
            top = min(top + pack, p.site_max[i])
        packs = m.new_int_var(0, max(0, top // pack + 1), f"packs{i}")
        tops.append(pack * max(0, top // pack + 1))
        q.append(packs * pack)
        if p.site_max:
            m.add(q[i] <= p.site_max[i])
        if p.min_qty:
            m.add(q[i] >= p.min_qty[i])
    if p.capacity is not None:
        m.add(sum(q) <= p.capacity)
    if p.budget is not None and p.unit_cost:
        m.add(sum(c * x for c, x in zip(p.unit_cost, q, strict=True)) <= p.budget)
    # Scenarios with equal demand at a site share one shortage variable.
    short: list[dict[int, object]] = []
    waste: list[dict[int, object]] = []
    for i in range(n):
        si, wi = {}, {}
        for v in np.unique(d[:, i]).tolist():
            si[v] = m.new_int_var(0, v, "")
            wi[v] = m.new_int_var(0, tops[i], "")
            m.add(si[v] >= v - q[i])
            m.add(wi[v] == q[i] - v + si[v])
        short.append(si)  # type: ignore[arg-type]
        waste.append(wi)  # type: ignore[arg-type]
        if p.min_fill is not None:
            count = {v: int((d[:, i] == v).sum()) for v in si}
            m.add(sum(count[v] * si[v] for v in si) <= int(_allowed_shortage(p)[i]))
    k, risk = p.tail, round(100 * p.risk)
    if not feasibility_only:
        terms = []
        for i in range(n):
            values, counts = np.unique(d[:, i], return_counts=True)
            for v, c in zip(values.tolist(), counts.tolist(), strict=True):
                terms += [100 * k * c * p.shortage[i] * short[i][v], 100 * k * c * p.excess[i] * waste[i][v]]  # type: ignore[operator]  # fmt: skip
        if risk:
            # Tight bounds matter: loose ones overflow the 64-bit objective.
            worst = sum(
                max(int(d[:, i].max()) * p.shortage[i], tops[i] * p.excess[i]) for i in range(n)
            )
            t = m.new_int_var(0, worst, "var")
            terms.append(risk * n_s * k * t)
            for s in range(n_s):
                z = m.new_int_var(0, worst, "")
                m.add(z >= sum(p.shortage[i] * short[i][d[s, i]] + p.excess[i] * waste[i][d[s, i]]  # type: ignore[operator,misc]
                               for i in range(n)) - t)  # fmt: skip
                terms.append(risk * n_s * z)
        m.minimize(sum(terms))
    solver = cp_model.CpSolver()
    # One worker and a limit on work done, not on time passed: a busy machine must not change the plan.
    # The wall clock is only a backstop.
    solver.parameters.num_workers = 1
    solver.parameters.max_deterministic_time = seconds / 10
    solver.parameters.max_time_in_seconds = 4 * seconds
    solver.parameters.random_seed = 42
    code = solver.solve(m)
    if code == cp_model.MODEL_INVALID:
        raise ValueError(f"invalid allocation model: {m.validate()[:200]}")
    if code == cp_model.INFEASIBLE:
        return Allocation("INFEASIBLE")
    if code not in (cp_model.OPTIMAL, cp_model.FEASIBLE):
        return Allocation("TIMEOUT")
    plan = tuple(int(solver.value(x)) for x in q)
    if feasibility_only:
        return Allocation("FEASIBLE", plan)
    mean, cvar, objective = score(p, np.array(plan))
    bound = solver.best_objective_bound / (100 * k * n_s)
    gap = 0.0 if code == cp_model.OPTIMAL else max(0.0, (objective - bound) / max(objective, 1e-9))
    return Allocation("OPTIMAL" if code == cp_model.OPTIMAL else "FEASIBLE", plan, mean, cvar,
                      objective, bound, gap)  # fmt: skip


def greedy(p: Problem) -> np.ndarray | None:
    """Add the package with the best loss reduction per unit until nothing helps. Returns a plan only
    if it satisfies every hard constraint."""
    pack = np.array(p.package or (1,) * p.sites)
    q = np.ceil(np.array(p.min_qty or (0,) * p.sites) / pack).astype(int) * pack
    current = score(p, q)[2]
    while True:
        best = None
        for i in range(p.sites):
            trial = q.copy()
            trial[i] += pack[i]
            if [v for v in violations(replace(p, min_fill=None), trial)]:
                continue
            gain = (current - score(p, trial)[2]) / pack[i]
            if best is None or gain > best[0]:
                best = (gain, trial)
        unmet = p.min_fill is not None and violations(p, q)
        if best is None or (best[0] <= 0 and not unmet):
            break
        q, current = best[1], score(p, best[1])[2]
    return None if violations(p, q) else q


def explain_infeasible(p: Problem) -> list[str]:
    """Which single constraint, if removed, would make the problem feasible."""
    relaxations = {
        "shared capacity": {"capacity": None},
        "site limits": {"site_max": None},
        "minimum quantities": {"min_qty": None},
        "package multiples": {"package": None},
        "budget": {"budget": None},
        "minimum fill rate": {"min_fill": None},
    }
    out = []
    if p.min_qty and p.capacity is not None and sum(p.min_qty) > p.capacity:
        out.append(f"minimum quantities add up to {sum(p.min_qty)}, above the capacity {p.capacity}")  # fmt: skip
    for name, change in relaxations.items():
        if getattr(p, next(iter(change))) is None:
            continue
        if _solve(replace(p, **change), 2.0, feasibility_only=True).status == "FEASIBLE":  # type: ignore[arg-type]
            out.append(f"feasible again without the {name} constraint")
    return out or ["no single constraint explains it; at least two conflict"]


def allocate(p: Problem, seconds: float = 5.0) -> Allocation:
    a = _solve(p, seconds)
    if a.status == "INFEASIBLE":
        return replace(a, reasons=explain_infeasible(p))
    if a.status == "TIMEOUT":
        q = greedy(p)
        if q is None:
            return replace(a, reasons=["time limit reached and the fallback met no valid plan"])
        mean, cvar, objective = score(p, q)
        return Allocation("TIMEOUT", tuple(int(x) for x in q), mean, cvar, objective,
                          source="greedy fallback", reasons=["time limit reached before a solution"])  # fmt: skip
    assert a.quantities is not None
    if (
        a.status == "FEASIBLE"
        and (q := greedy(p)) is not None
        and score(p, q)[2] < (a.objective or 0)
    ):
        mean, cvar, objective = score(
            p, q
        )  # stopped early: keep the better plan and the proven bound
        a = replace(a, quantities=tuple(int(x) for x in q), expected_loss=mean, cvar=cvar, objective=objective,
                    gap=max(0.0, (objective - (a.bound or 0)) / max(objective, 1e-9)), source="greedy fallback")  # fmt: skip
    assert a.quantities is not None
    broken = violations(p, np.array(a.quantities))
    if broken:  # independent check; a solver or model defect must not become an order
        raise RuntimeError(f"solver returned an invalid plan: {broken}")
    return a


def integer_quantity(x: float) -> int:
    return max(0, math.floor(x + 0.5))

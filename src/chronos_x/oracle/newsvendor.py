"""Single-period cost-aware preparation quantity.

L(q, D) = cu * max(D - q, 0) + co * max(q - D, 0),   alpha = cu / (cu + co).

Unconstrained, the optimum is the smallest q with F(q) >= alpha. We do not rely on that
closed form: we minimise expected loss exactly over integer q for a declared discrete demand
distribution, which also handles capacity limits and ties (smallest q wins).

For model forecasts the declared distribution is: the quantile function interpolated
piecewise-linearly between emitted levels and extended linearly beyond the outermost pair,
clipped at zero, evaluated at N equally weighted mid-point probabilities.
"""

import math
from dataclasses import dataclass

import numpy as np

from chronos_x.chronos.uncertainty.scenarios import quantile_function

DISTRIBUTION_METHOD = (
    "piecewise-linear quantile interpolation between emitted levels, linear tail extrapolation, "
    "clipped at 0, 2000 equal-probability mid-points"
)


def loss(q: float, demand: float, cu: float, co: float) -> float:
    return cu * max(demand - q, 0) + co * max(q - demand, 0)


def critical_ratio(cu: float, co: float) -> float:
    if cu <= 0 or co <= 0:
        raise ValueError("shortage and excess costs must be positive")
    return cu / (cu + co)


def scenarios_from_quantiles(
    levels: tuple[float, ...], values: np.ndarray, n: int = 2000
) -> np.ndarray:
    return quantile_function(levels, values, (np.arange(n) + 0.5) / n)


def expected_losses(
    qs: np.ndarray, demand: np.ndarray, probs: np.ndarray, cu: float, co: float
) -> np.ndarray:
    d = demand[None, :]
    q = qs[:, None].astype(float)
    return (cu * np.maximum(d - q, 0) + co * np.maximum(q - d, 0)) @ probs


@dataclass(frozen=True)
class Decision:
    quantity: int
    unconstrained_quantity: int
    expected_loss: float
    critical_ratio: float
    capacity_binding: bool
    curve: list[tuple[int, float]]


def decide(
    demand: np.ndarray, probs: np.ndarray | None, cu: float, co: float, capacity: int | None = None
) -> Decision:
    demand = np.asarray(demand, float)
    probs = np.full(len(demand), 1 / len(demand)) if probs is None else np.asarray(probs, float)
    if not math.isclose(float(probs.sum()), 1.0, rel_tol=1e-9):
        raise ValueError("probabilities must sum to 1")
    if capacity is not None and capacity < 0:
        raise ValueError("capacity must be non-negative")
    alpha = critical_ratio(cu, co)
    qs = np.arange(0, int(math.ceil(demand.max())) + 1)
    el = expected_losses(qs, demand, probs, cu, co)
    best = int(qs[np.argmin(el)])  # argmin returns the first, i.e. smallest, tie
    n_feasible = len(qs) if capacity is None else min(capacity + 1, len(qs))  # a prefix of qs
    q = int(np.argmin(el[:n_feasible]))
    return Decision(
        q, best, float(el[q]), alpha, q != best, list(zip(qs.tolist(), el.tolist(), strict=True))
    )

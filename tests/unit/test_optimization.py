"""T08 hand checks from §8. Expected values are written by hand from the specification."""

import itertools

import numpy as np
import pytest

from chronos_x.oracle.newsvendor import critical_ratio, decide, loss, scenarios_from_quantiles
from chronos_x.oracle.solver import brute_force_allocation


def test_cost_ranking_reversal() -> None:
    # Demand 10, cu 10, co 1: order 9 has smaller absolute error but larger loss than order 12.
    assert (abs(9 - 10), abs(12 - 10)) == (1, 2)
    assert (loss(9, 10, 10, 1), loss(12, 10, 10, 1)) == (10, 2)


def test_three_point_distribution_and_capacity() -> None:
    demand = np.array([8, 10, 14])
    assert critical_ratio(4, 1) == pytest.approx(0.8)
    d = decide(demand, None, cu=4, co=1)
    assert d.quantity == 14 and not d.capacity_binding
    d11 = decide(demand, None, cu=4, co=1, capacity=11)
    assert d11.quantity == 11 and d11.capacity_binding


def test_two_site_shared_capacity() -> None:
    plan, total = brute_force_allocation(demands=[6, 5], capacity=8, shortage=[4, 1], excess=[1, 1])
    assert plan == (6, 2) and total == 3


def test_smallest_quantity_wins_ties() -> None:
    # Two equally likely demands 0 and 10 with cu == co: every q in [0, 10] costs 5.
    assert decide(np.array([0, 10]), None, cu=1, co=1).quantity == 0


@pytest.mark.parametrize("seed", range(25))
def test_decide_matches_quantile_rule_on_random_instances(seed: int) -> None:
    rng = np.random.default_rng(seed)
    demand = rng.integers(0, 30, size=rng.integers(1, 6))
    probs = rng.dirichlet(np.ones(len(demand)))
    cu, co = int(rng.integers(1, 10)), int(rng.integers(1, 10))
    alpha = cu / (cu + co)
    order = np.argsort(demand, kind="stable")
    cdf = np.cumsum(probs[order])
    rule = int(demand[order][np.searchsorted(cdf, alpha - 1e-12)])
    got = decide(demand, probs, cu, co)
    exact = min(
        range(31),
        key=lambda q: (sum(p * loss(q, x, cu, co) for x, p in zip(demand, probs, strict=True)), q),
    )
    assert got.quantity == exact
    assert got.expected_loss == pytest.approx(
        sum(p * loss(rule, x, cu, co) for x, p in zip(demand, probs, strict=True))
    )


def test_scenarios_are_monotone_and_nonnegative() -> None:
    s = scenarios_from_quantiles((0.1, 0.5, 0.9), np.array([1.0, 5.0, 12.0]))
    assert np.all(np.diff(s) >= 0) and s.min() >= 0
    assert np.quantile(s, 0.5) == pytest.approx(5.0, abs=0.05)


def test_brute_force_is_exhaustive() -> None:
    plan, total = brute_force_allocation([3, 2], capacity=3, shortage=[2, 5], excess=[1, 1])
    best = min(
        (2 * max(3 - a, 0) + max(a - 3, 0) + 5 * max(2 - b, 0) + max(b - 2, 0), (a, b))
        for a, b in itertools.product(range(4), range(4))
        if a + b <= 3
    )
    assert (total, plan) == best

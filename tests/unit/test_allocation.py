"""T08 and T09 for the constrained solver, checked against enumeration."""

import numpy as np
import pytest

from chronos_x.oracle.allocation import Problem, allocate, greedy, score, violations
from chronos_x.oracle.solver import brute_force


def test_t08_two_site_hand_case() -> None:
    p = Problem(np.array([[6, 5]]), (4, 1), (1, 1), capacity=8)
    a = allocate(p)
    assert (a.status, a.quantities, a.expected_loss) == ("OPTIMAL", (6, 2), 3)
    assert brute_force(p) == ((6, 2), 3)


def test_t08_discrete_newsvendor_and_capacity() -> None:
    p = Problem(np.array([[8], [10], [14]]), (4,), (1,))
    assert allocate(p).quantities == (14,)
    assert allocate(Problem(p.demand, (4,), (1,), capacity=11)).quantities == (11,)


@pytest.mark.parametrize("seed", range(12))
def test_random_constrained_instances_match_enumeration(seed: int) -> None:
    rng = np.random.default_rng(seed)
    n = int(rng.integers(2, 4))
    ints = lambda lo, hi: tuple(int(x) for x in rng.integers(lo, hi, n))  # noqa: E731
    p = Problem(
        rng.integers(0, 9, (5, n)), ints(1, 9), ints(1, 9), capacity=int(rng.integers(5, 16)),
        site_max=ints(4, 9) if seed % 2 else None, min_qty=ints(0, 3) if seed % 3 else None,
        package=ints(1, 4) if seed % 4 else None, unit_cost=ints(1, 5),
        budget=int(rng.integers(15, 50)), min_fill=0.4 if seed % 5 == 0 else None,
        risk=0.5 if seed % 2 else 0.0, beta=0.6,
    )  # fmt: skip
    exact, a = brute_force(p), allocate(p)
    if exact is None:
        assert a.status == "INFEASIBLE" and a.reasons and a.quantities is None
        return
    assert a.status == "OPTIMAL" and a.quantities is not None and a.objective is not None
    assert a.objective == pytest.approx(exact[1], abs=1e-6)
    assert violations(p, np.array(a.quantities)) == []
    fallback = greedy(p)
    if fallback is not None:  # valid under the same constraints, never better than the optimum
        assert violations(p, fallback) == []
        assert score(p, fallback)[2] >= exact[1] - 1e-9


def test_t09_infeasible_minimum_is_explained_and_never_returned_as_a_plan() -> None:
    p = Problem(np.array([[6, 5], [7, 4]]), (4, 1), (1, 1), capacity=8, min_qty=(6, 5))
    a = allocate(p)
    assert a.status == "INFEASIBLE" and a.quantities is None
    text = " ".join(a.reasons)
    assert "add up to 11" in text and "capacity" in text and "minimum quantities" in text


def test_joint_scenarios_and_tail_risk_change_the_plan() -> None:
    rng = np.random.default_rng(0)
    d = np.round(rng.gamma(4, 10, (150, 2))).astype(int)
    neutral = allocate(Problem(d, (5, 5), (2, 2), capacity=90))
    averse = allocate(Problem(d, (5, 5), (2, 2), capacity=90, risk=2.0))
    assert neutral.status == averse.status == "OPTIMAL"
    assert averse.cvar <= neutral.cvar and averse.expected_loss >= neutral.expected_loss  # type: ignore[operator]


@pytest.mark.parametrize("bad", [{"shortage": (0,)}, {"package": (0,)}, {"budget": 5}])
def test_invalid_problems_are_refused(bad: dict) -> None:
    with pytest.raises(ValueError):
        Problem(**({"demand": np.array([[1]]), "shortage": (1,), "excess": (1,)} | bad))


def test_a_stopped_search_is_repeatable_and_never_worse_than_greedy() -> None:
    rng = np.random.default_rng(1)
    d = np.maximum(0, rng.normal(150, 40, (120, 8))).round().astype(int)
    p = Problem(d, (600,) * 8, (250,) * 8, capacity=1080, risk=0.5)
    first, second = allocate(p, seconds=0.5), allocate(p, seconds=0.5)
    assert first == second and first.quantities is not None
    q = greedy(p)
    assert q is not None and score(p, np.array(first.quantities))[2] <= score(p, q)[2] + 1e-9
    assert first.status in ("FEASIBLE", "TIMEOUT")

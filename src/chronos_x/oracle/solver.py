"""Exact reference solvers for tiny instances (enumeration). Used to check CP-SAT."""

import itertools
from collections.abc import Sequence

import numpy as np

from chronos_x.oracle.allocation import Problem, score, violations


def brute_force(p: Problem, limit: int = 2_000_000) -> tuple[tuple[int, ...], float] | None:
    """Enumerate every plan; None means infeasible. Ties take the lexicographically smallest plan."""
    top = [int(p.demand[:, i].max()) for i in range(p.sites)]
    if p.min_qty:
        top = [max(a, b) for a, b in zip(top, p.min_qty, strict=True)]
    if p.package:
        top = [t + k for t, k in zip(top, p.package, strict=True)]
    size = int(np.prod([t + 1 for t in top]))
    if size > limit:
        raise ValueError(f"{size} plans is too many to enumerate")
    best: tuple[float, tuple[int, ...]] | None = None
    for plan in itertools.product(*(range(t + 1) for t in top)):
        q = np.array(plan)
        if violations(p, q):
            continue
        cand = (score(p, q)[2], plan)
        if best is None or cand[0] < best[0] - 1e-9:
            best = cand
    return None if best is None else (best[1], best[0])


def brute_force_allocation(
    demands: Sequence[int], capacity: int, shortage: Sequence[int], excess: Sequence[int]
) -> tuple[tuple[int, ...], int]:
    """Deterministic demands with one shared capacity."""
    out = brute_force(Problem(np.array([demands]), tuple(shortage), tuple(excess), capacity))
    assert out is not None  # an empty plan is always allowed here
    return out[0], round(out[1])

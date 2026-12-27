"""Quantile-averaging ensembles whose weights only ever see matured, earlier out-of-fold errors.

- equal: the mean of the members' quantiles.
- weighted: non-negative weights summing to one that minimise pinball loss on matured folds (an exact
  linear programme).
- selector: per lead bucket, the member with the lowest matured pinball loss.
With too little matured evidence the last two fall back to equal weights, and the fallback is counted.
"""

from collections.abc import Sequence
from dataclasses import dataclass, replace

import numpy as np
from scipy.optimize import linprog

from chronos_x.chronos.interfaces import tidy_quantiles
from chronos_x.chronos.selection.origins import FoldRows, matured_labels
from chronos_x.ingestion.revisions import Revision

MIN_ROWS = 14
KINDS = ("ensemble_equal", "ensemble_weighted", "ensemble_selector")


def bucket(lead: int) -> int:
    return 0 if lead <= 3 else 1 if lead <= 7 else 2 if lead <= 28 else 3


def fit_weights(y: np.ndarray, q: np.ndarray, levels: tuple[float, ...]) -> np.ndarray:
    """q: (members, rows, levels). Minimise mean pinball over the simplex."""
    k, n, m = q.shape
    a = q.reshape(k, -1).T
    target, tau = np.repeat(y, m), np.tile(levels, n)
    rows = len(target)
    # variables: weights, under-forecast u >= 0, over-forecast v >= 0 with a.w + u - v = y
    cost = np.concatenate([np.zeros(k), tau, 1 - tau])
    eq = np.block([[a, np.eye(rows), -np.eye(rows)], [np.ones((1, k)), np.zeros((1, 2 * rows))]])
    res = linprog(cost, A_eq=eq, b_eq=np.append(target, 1.0), bounds=(0, None), method="highs")
    if not res.success:
        return np.full(k, 1 / k)
    w = np.clip(res.x[:k], 0, None)
    return w / w.sum()


@dataclass(frozen=True)
class Combiner:
    members: tuple[str, ...]
    weights: np.ndarray
    choice: dict[int, int]  # lead bucket -> member index
    fallback: bool

    def apply(self, kind: str, q: np.ndarray, leads: Sequence[int]) -> np.ndarray:
        """q: (members, rows, levels) -> (rows, levels)."""
        if kind == "ensemble_equal" or self.fallback:
            return tidy_quantiles(q.mean(axis=0))
        if kind == "ensemble_weighted":
            return tidy_quantiles(np.tensordot(self.weights, q, axes=1))
        default = int(np.argmax(self.weights))
        pick = [self.choice.get(bucket(lead), default) for lead in leads]
        return tidy_quantiles(q[pick, np.arange(q.shape[1])])


def fit_combiner(
    members: tuple[str, ...], y: np.ndarray, q: np.ndarray, leads: np.ndarray,
    levels: tuple[float, ...],
) -> Combiner:  # fmt: skip
    k = len(members)
    if len(y) < MIN_ROWS:
        return Combiner(members, np.full(k, 1 / k), {}, True)
    if len(y) > 400:  # the most recent rows bound the size of the linear programme
        y, q, leads = y[-400:], q[:, -400:], leads[-400:]
    tau = np.asarray(levels)
    diff = y[None, :, None] - q
    loss = np.maximum(tau * diff, (tau - 1) * diff).mean(axis=2)
    buckets = np.array([bucket(int(lead)) for lead in leads])
    choice = {int(b): int(np.argmin(loss[:, buckets == b].mean(axis=1)))
              for b in np.unique(buckets) if (buckets == b).sum() >= 6}  # fmt: skip
    return Combiner(members, fit_weights(y, q, levels), choice, False)


def _aligned(folds: list[FoldRows]) -> tuple[tuple[str, ...], dict[object, dict[str, FoldRows]]]:
    members = tuple(dict.fromkeys(f.model for f in folds))
    by_origin: dict[object, dict[str, FoldRows]] = {}
    for f in folds:
        by_origin.setdefault(f.origin, {})[f.model] = f
    complete = {o: d for o, d in sorted(by_origin.items()) if len(d) == len(members)}  # type: ignore[type-var]
    return members, complete


def ensemble_folds(
    ledger: Sequence[Revision], folds: list[FoldRows], levels: tuple[float, ...]
) -> tuple[list[FoldRows], Combiner | None, int]:
    """Out-of-fold ensemble rows, the combiner for the final forecast, and the fallback count.
    Origins where a member failed are skipped so that every member sees the same rows."""
    members, complete = _aligned(folds)
    if len(members) < 2 or not complete:
        return [], None, 0
    out: list[FoldRows] = []
    fallbacks = 0
    done: list[dict[str, FoldRows]] = []
    for d in complete.values():
        ref = d[members[0]]
        ys, qs, ls = [], [], []
        for prev in done:
            y, keep = matured_labels(ledger, prev[members[0]], ref.origin)
            ys.append(y)
            qs.append(np.stack([prev[m].q[keep] for m in members]))
            ls.append(np.asarray(prev[members[0]].leads)[keep])
        c = _fit(members, ys, qs, ls, levels)
        fallbacks += c.fallback
        q = np.stack([d[m].q for m in members])
        out += [replace(ref, model=k, q=c.apply(k, q, ref.leads)) for k in KINDS]
        done.append(d)
    final = _fit(members, [d[members[0]].y for d in done],
                 [np.stack([d[m].q for m in members]) for d in done],
                 [np.asarray(d[members[0]].leads) for d in done], levels)  # fmt: skip
    return out, final, fallbacks


def _fit(members: tuple[str, ...], ys: list[np.ndarray], qs: list[np.ndarray],
         ls: list[np.ndarray], levels: tuple[float, ...]) -> Combiner:  # fmt: skip
    if not ys:
        k = len(members)
        return Combiner(members, np.full(k, 1 / k), {}, True)
    return fit_combiner(
        members, np.concatenate(ys), np.concatenate(qs, axis=1), np.concatenate(ls), levels
    )

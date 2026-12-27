"""Simple baselines that only define a point rule. Intervals come from each rule's own empirical
h-step errors at past anchors of the visible history (no distributional assumption, no future data).

Croston's method (Croston, 1972) smooths non-zero demand sizes and the intervals between them
separately; the forecast is size / interval. Sparse-history fallbacks are recorded in `notes`.
"""

import math
from collections.abc import Callable
from datetime import date

import numpy as np

from chronos_x.chronos.interfaces import History, ModelInfo, RefitOnLoad, tidy_quantiles

PointRule = Callable[[np.ndarray, int], float]  # (past values up to the anchor, lead) -> point


def _observed(past: np.ndarray) -> np.ndarray:
    return past[~np.isnan(past)]


def last_value(past: np.ndarray, lead: int) -> float:
    return float(_observed(past)[-1])


def trailing_mean(past: np.ndarray, lead: int, window: int = 28) -> float:
    return float(np.nanmean(past[-window:]))


def drift(past: np.ndarray, lead: int) -> float:
    """Random walk with drift: last value plus the average historical change per day (FPP3 §5.2)."""
    idx = np.flatnonzero(~np.isnan(past))
    first, last = idx[0], idx[-1]
    slope = (past[last] - past[first]) / (last - first) if last > first else 0.0
    return float(past[last] + slope * (len(past) - 1 - last + lead))


def croston(past: np.ndarray, lead: int, alpha: float = 0.1) -> float:
    y = _observed(past)
    nz = np.flatnonzero(y > 0)
    if len(nz) == 0:
        return 0.0
    size, gap, last = float(y[nz[0]]), float(nz[0] + 1), nz[0]
    for i in nz[1:]:
        size += alpha * (y[i] - size)
        gap += alpha * ((i - last) - gap)
        last = i
    return size / gap


class EmpiricalBaseline(RefitOnLoad):
    def __init__(self, name: str, rule: PointRule, min_history: int = 2, anchors: int = 120):
        self.info = ModelInfo(name, min_history, "direct point rule", "empirical h-step errors")
        self.rule, self.anchors = rule, anchors
        self.notes: list[str] = []

    def fit(self, history: History, max_lead: int) -> None:
        if np.isfinite(history.values).sum() < self.info.min_history:
            raise ValueError(f"needs {self.info.min_history} observed days")
        self.h, self.max_lead = history, max_lead
        y, labels = history.values, history.labels()
        n = len(y)
        self.errors: dict[int, np.ndarray] = {}
        for lead in range(1, max_lead + 1):
            errs = []
            for a in range(max(self.info.min_history, n - lead - self.anchors), n - lead):
                past = y[: a + 1]
                if np.isfinite(past).sum() >= self.info.min_history and not np.isnan(
                    labels[a + lead]
                ):
                    errs.append(labels[a + lead] - self.rule(past, lead))
            self.errors[lead] = np.asarray(errs)

    def _error_quantiles(self, lead: int, quantiles: tuple[float, ...]) -> np.ndarray:
        e = self.errors.get(lead, np.array([]))
        if len(e) >= 20:
            return np.quantile(e, quantiles)
        pooled = np.concatenate([v for v in self.errors.values()]) if self.errors else np.array([])
        if len(pooled) >= 20:
            self.notes.append(f"lead {lead}: {len(e)} errors; pooled all leads")
            return np.quantile(pooled, quantiles)
        self.notes.append(f"lead {lead}: too few errors for an interval; point only")
        return np.zeros(len(quantiles))

    def predict(self, targets: list[date], quantiles: tuple[float, ...]) -> np.ndarray:
        out = np.empty((len(targets), len(quantiles)))
        for j, t in enumerate(targets):
            lead = (t - self.h.last).days
            point = self.rule(self.h.values, lead)
            if not math.isfinite(point):
                raise ValueError("no visible observations for the point rule")
            out[j] = point + self._error_quantiles(lead, quantiles)
        return tidy_quantiles(out)


BASELINES: dict[str, Callable[[], EmpiricalBaseline]] = {
    "last_value": lambda: EmpiricalBaseline("last_value", last_value),
    "trailing_mean": lambda: EmpiricalBaseline("trailing_mean", trailing_mean, min_history=7),
    "drift": lambda: EmpiricalBaseline("drift", drift),
    "croston": lambda: EmpiricalBaseline("croston", croston),
}

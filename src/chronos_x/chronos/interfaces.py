"""Model contract shared by every forecaster.

A History holds one series as visible at a cutoff: a dense daily array where NaN means
"no visible value". Censored days (sold out) are lower bounds on demand; models must not
treat them as exact labels. Forecasts target dates strictly after history.last.
"""

from bisect import bisect_right
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any, Protocol

import numpy as np

from chronos_x.core.clock import origin_instant

QUANTILES = (0.05, 0.1, 0.25, 0.5, 0.75, 0.9, 0.95)


@dataclass(frozen=True)
class CovariateBook:
    """Known-future covariates by publication vintage: (name, target) -> ascending (visible_at, value).

    Lookups always name an as-of instant, so a value published later (a revised forecast or the
    realized weather) cannot be read by an earlier anchor.
    """

    names: tuple[str, ...]
    vintages: dict[tuple[str, date], tuple[list[datetime], list[float]]]

    @classmethod
    def from_rows(cls, rows: Iterable[tuple[str, date, float, datetime]]) -> "CovariateBook":
        book: dict[tuple[str, date], tuple[list[datetime], list[float]]] = {}
        for name, target, value, visible_at in sorted(rows, key=lambda r: r[3]):
            at, vals = book.setdefault((name, target), ([], []))
            at.append(visible_at)
            vals.append(value)
        return cls(tuple(sorted({n for n, _ in book})), book)

    def value(self, name: str, target: date, as_of: datetime) -> float:
        at, vals = self.vintages.get((name, target), ([], []))
        i = bisect_right(at, as_of)
        return vals[i - 1] if i else float("nan")

    def matrix(self, start: date, anchors: np.ndarray, targets: np.ndarray) -> np.ndarray:
        """Value of each covariate for each target as published by the evening of its anchor day."""
        out = np.empty((len(anchors), len(self.names)))
        for i, (a, t) in enumerate(zip(anchors.tolist(), targets.tolist(), strict=True)):
            as_of, day = origin_instant(start + timedelta(a)), start + timedelta(t)
            out[i] = [self.value(n, day, as_of) for n in self.names]
        return out

    def rows(self) -> list[tuple[str, date, float, datetime]]:
        return [(n, d, v, a) for (n, d), (at, vs) in self.vintages.items()
                for a, v in zip(at, vs, strict=True)]  # fmt: skip


@dataclass(frozen=True)
class History:
    start: date
    values: np.ndarray
    censored: np.ndarray
    exog: CovariateBook | None = None

    @property
    def last(self) -> date:
        return self.start + timedelta(len(self.values) - 1)

    def index(self, d: date) -> int:
        return (d - self.start).days

    @classmethod
    def from_points(
        cls, points: dict[date, tuple[float, bool]], exog: CovariateBook | None = None
    ) -> "History":
        if not points:
            raise ValueError("history is empty")
        start, last = min(points), max(points)
        n = (last - start).days + 1
        values, censored = np.full(n, np.nan), np.zeros(n, bool)
        for d, (v, c) in points.items():
            values[(d - start).days], censored[(d - start).days] = v, c
        return cls(start, values, censored, exog)

    def truncate(self, last: date) -> "History":
        k = self.index(last) + 1
        return History(self.start, self.values[:k], self.censored[:k], self.exog)

    def recent(self, days: int) -> "History":
        k = max(0, len(self.values) - days)
        return History(self.start + timedelta(k), self.values[k:], self.censored[k:], self.exog)

    def labels(self) -> np.ndarray:
        """Values usable as exact training labels: censored days are masked."""
        return np.where(self.censored, np.nan, self.values)


@dataclass(frozen=True)
class ModelInfo:
    name: str
    min_history: int
    multi_step: str
    uncertainty: str


class Forecaster(Protocol):
    info: ModelInfo
    notes: list[str]

    def fit(self, history: History, max_lead: int) -> None: ...

    def predict(self, targets: list[date], quantiles: tuple[float, ...]) -> np.ndarray:
        """Return an array of shape (len(targets), len(quantiles)), monotone in quantile."""
        ...

    def rebase(self, history: History) -> None:
        """Forecast from newer history with the fitted parameters unchanged (no refit)."""
        ...

    def state(self) -> tuple[dict[str, Any], dict[str, np.ndarray]]:
        """JSON-safe metadata and numeric arrays that are sufficient to restore the fit."""
        ...

    def restore(
        self, history: History, max_lead: int, meta: dict[str, Any], arrays: dict[str, np.ndarray]
    ) -> None: ...


class RefitOnLoad:
    """Persistence for deterministic, inexpensive models: the artifact is history plus config, and
    loading repeats the seeded fit. No serialized code objects are involved."""

    h: History

    def rebase(self, history: History) -> None:
        self.h = history

    def state(self) -> tuple[dict[str, Any], dict[str, np.ndarray]]:
        return {}, {}

    def restore(
        self, history: History, max_lead: int, meta: dict[str, Any], arrays: dict[str, np.ndarray]
    ) -> None:
        self.fit(history, max_lead)  # type: ignore[attr-defined]


def tidy_quantiles(q: np.ndarray) -> np.ndarray:
    """Non-negative count forecasts with non-crossing quantiles."""
    return np.sort(np.clip(q, 0, None), axis=-1)

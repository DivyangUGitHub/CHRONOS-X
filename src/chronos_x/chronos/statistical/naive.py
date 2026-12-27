"""Weekly seasonal naive: y(T) = y(T - 7k), k = ceil(lead / 7).

Intervals use empirical one-season residuals y(t) - y(t-7) from the visible history, scaled by
sqrt(k) (Hyndman & Athanasopoulos, FPP3 §5.5). Missing seasonal lags step back whole weeks;
with no usable lag the trailing 28-day mean is used and the fallback is recorded.
"""

import math
from datetime import date

import numpy as np

from chronos_x.chronos.interfaces import History, ModelInfo, RefitOnLoad, tidy_quantiles


class SeasonalNaive(RefitOnLoad):
    info = ModelInfo("seasonal_naive", min_history=7, multi_step="seasonal lag",
                     uncertainty="empirical seasonal residuals x sqrt(k)")  # fmt: skip

    def __init__(self, season: int = 7, max_weeks_back: int = 8):
        self.season, self.max_weeks_back = season, max_weeks_back
        self.notes: list[str] = []

    def fit(self, history: History, max_lead: int) -> None:
        self.h, self.max_lead = history, max_lead
        y = history.labels()
        res = y[self.season :] - y[: -self.season]
        self.residuals = res[~np.isnan(res)]
        if len(self.residuals) < 20:
            self.notes.append(
                f"only {len(self.residuals)} seasonal residuals; intervals unreliable"
            )

    def point(self, target: date) -> float:
        h, s = self.h, self.season
        k = math.ceil((target - h.last).days / s)
        for extra in range(self.max_weeks_back):
            i = h.index(target) - s * (k + extra)
            if 0 <= i < len(h.values) and not np.isnan(h.values[i]):
                return float(h.values[i])
        tail = h.values[-28:]
        if np.isnan(tail).all():
            raise ValueError("no visible observations in the last 28 days")
        self.notes.append(f"{target}: no seasonal lag within {self.max_weeks_back} weeks; "
                          "used trailing 28-day mean")  # fmt: skip
        return float(np.nanmean(tail))

    def predict(self, targets: list[date], quantiles: tuple[float, ...]) -> np.ndarray:
        out = np.empty((len(targets), len(quantiles)))
        rq = (
            np.quantile(self.residuals, quantiles)
            if len(self.residuals)
            else np.zeros(len(quantiles))
        )
        for j, t in enumerate(targets):
            k = math.ceil((t - self.h.last).days / self.season)
            out[j] = self.point(t) + rq * math.sqrt(k)
        return tidy_quantiles(out)

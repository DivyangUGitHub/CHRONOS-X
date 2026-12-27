"""ETS, ARIMA, SARIMA and SARIMAX in state-space form (statsmodels).

The Kalman filter handles missing and masked (censored) days without imputation. Each family has a
small fixed candidate list; the lowest AIC on the training window wins. Candidates that fail or do
not converge are recorded in `notes`, never hidden. Intervals are Gaussian h-step intervals, clipped
at zero. Persistence stores the parameter vector and re-filters the history on load.
"""

import warnings
from collections.abc import Callable
from datetime import date, timedelta
from typing import Any

import numpy as np
from scipy.stats import norm

from chronos_x.chronos.interfaces import History, ModelInfo, tidy_quantiles

Order = tuple[int, int, int]
Seasonal = tuple[int, int, int, int]
NONE: Seasonal = (0, 0, 0, 0)
CANDIDATES: dict[str, list[tuple[Order, Seasonal]]] = {
    "arima": [((1, 1, 1), NONE), ((0, 1, 1), NONE), ((2, 1, 2), NONE)],
    "sarima": [((1, 0, 1), (0, 1, 1, 7)), ((0, 1, 1), (0, 1, 1, 7)), ((1, 0, 0), (1, 1, 0, 7))],
    "sarimax": [((1, 0, 1), (0, 1, 1, 7)), ((0, 1, 1), (0, 1, 1, 7))],
}
WINDOW = 730  # at most two years of training days, which bounds the fit time


class StateSpace:
    def __init__(self, family: str):
        self.family = family
        self.info = ModelInfo(family, 42, "recursive state-space", "Gaussian h-step variance")
        self.notes: list[str] = []

    def _exog(self, h: History, targets: np.ndarray, anchors: np.ndarray) -> np.ndarray | None:
        if self.family != "sarimax" or not self.columns:
            return None
        assert h.exog is not None
        m = h.exog.matrix(h.start, anchors, targets)[:, self.columns]
        return (np.where(np.isnan(m), self.fill, m) - self.fill) / self.spread

    def _select_columns(self, h: History, idx: np.ndarray) -> None:
        """Training-window scaling; covariates that never vary there carry no signal."""
        self.columns: list[int] = []
        self.fill = self.spread = np.zeros(0)
        if self.family != "sarimax":
            return
        if h.exog is None:
            self.notes.append("no covariates supplied; fitted without exogenous regressors")
            return
        m = h.exog.matrix(h.start, idx - 1, idx)
        seen = ~np.isnan(m).all(axis=0)
        fill, spread = np.zeros(m.shape[1]), np.zeros(m.shape[1])
        fill[seen], spread[seen] = np.nanmean(m[:, seen], axis=0), np.nanstd(m[:, seen], axis=0)
        self.columns = np.flatnonzero(spread > 1e-9).tolist()
        self.fill, self.spread = fill[self.columns], spread[self.columns]

    def _model(self, h: History, spec: Any) -> Any:
        first = max((self.first_day - h.start).days, 0)
        idx = np.arange(first, len(h.values))
        y = h.labels()[idx]
        if self.family == "ets":
            from statsmodels.tsa.statespace.exponential_smoothing import ExponentialSmoothing

            return ExponentialSmoothing(
                y, trend=spec["trend"], damped_trend=spec["trend"], seasonal=7,
                initialization_method="concentrated",
            )  # fmt: skip
        from statsmodels.tsa.statespace.sarimax import SARIMAX

        order, seasonal = spec
        # An anchor one day before each target: the covariate value as published the evening before.
        return SARIMAX(y, exog=self._exog(h, idx, idx - 1), order=tuple(order),
                       seasonal_order=tuple(seasonal), enforce_stationarity=False,
                       enforce_invertibility=False,
                       trend="c" if order[1] + seasonal[1] == 0 else None)  # fmt: skip

    def _specs(self) -> list[Any]:
        if self.family == "ets":
            return [{"trend": False}, {"trend": True}]
        return list(CANDIDATES[self.family])

    def fit(self, history: History, max_lead: int) -> None:
        if np.isfinite(history.labels()).sum() < self.info.min_history:
            raise ValueError(f"needs {self.info.min_history} observed days")
        self.h, self.max_lead = history, max_lead
        n = len(history.values)
        self.first_day = history.start + timedelta(max(0, n - WINDOW))
        self._select_columns(history, np.arange(max(0, n - WINDOW), n))
        best: tuple[float, Any, Any] | None = None
        for spec in self._specs():
            try:
                with warnings.catch_warnings():
                    warnings.simplefilter("ignore")
                    res = self._model(history, spec).fit(disp=0, maxiter=60)
            except (ValueError, np.linalg.LinAlgError, IndexError) as e:
                self.notes.append(f"candidate {spec}: {type(e).__name__}")
                continue
            if not res.mle_retvals.get("converged", True):
                self.notes.append(f"candidate {spec}: optimizer hit its iteration limit")
            if np.isfinite(res.aic) and (best is None or res.aic < best[0]):
                best = (float(res.aic), spec, res)
        if best is None:
            raise ValueError("no candidate order could be estimated")
        _, self.spec, self.result = best
        self.params = np.asarray(self.result.params, float)

    def rebase(self, history: History) -> None:
        self.h = history
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            self.result = self._model(history, self.spec).filter(self.params)

    def predict(self, targets: list[date], quantiles: tuple[float, ...]) -> np.ndarray:
        leads = np.array([(t - self.h.last).days for t in targets])
        steps, last = int(leads.max()), len(self.h.values) - 1
        kw = {}
        future = self._exog(self.h, last + np.arange(1, steps + 1), np.full(steps, last))
        if future is not None:
            kw["exog"] = future
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            fc = self.result.get_forecast(steps, **kw)
            mean, var = np.asarray(fc.predicted_mean), np.asarray(fc.var_pred_mean)
        if not np.isfinite(mean).all():
            raise ValueError("forecast diverged")
        se = np.sqrt(np.maximum(var, 0))
        return tidy_quantiles(mean[leads - 1, None] + se[leads - 1, None] * norm.ppf(quantiles))

    def state(self) -> tuple[dict[str, Any], dict[str, np.ndarray]]:
        meta = {"spec": self.spec, "columns": self.columns, "first_day": self.first_day.isoformat()}
        return meta, {"params": self.params, "fill": self.fill, "spread": self.spread}

    def restore(
        self, history: History, max_lead: int, meta: dict[str, Any], arrays: dict[str, np.ndarray]
    ) -> None:
        self.max_lead, self.spec, self.columns = max_lead, meta["spec"], meta["columns"]
        self.first_day = date.fromisoformat(meta["first_day"])
        self.params, self.fill, self.spread = arrays["params"], arrays["fill"], arrays["spread"]
        self.rebase(history)


STATE_SPACE: dict[str, Callable[[], StateSpace]] = {
    f: (lambda f=f: StateSpace(f))  # type: ignore[misc]
    for f in ("ets", "arima", "sarima", "sarimax")
}

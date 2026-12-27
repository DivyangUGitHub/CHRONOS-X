"""Exploratory diagnostics on one as-of history. Analyst exploration only: nothing computed here
feeds model fitting or selection. Correlation and seasonality are descriptive, not causal."""

import warnings
from collections.abc import Sequence
from datetime import timedelta
from typing import Any

import numpy as np

from chronos_x.chronos.interfaces import History
from chronos_x.ingestion.revisions import Revision

MIN_STL, MIN_TESTS = 28, 60


def _clean(a: np.ndarray, digits: int = 3) -> list[float | None]:
    return [None if not np.isfinite(x) else round(float(x), digits) for x in a]


def _interpolated(y: np.ndarray) -> np.ndarray:
    ok = np.isfinite(y)
    return np.interp(np.arange(len(y)), np.flatnonzero(ok), y[ok])


def acf(y: np.ndarray, max_lag: int) -> list[float | None]:
    """Pairwise-complete autocorrelation: gaps are skipped, not filled."""
    out: list[float | None] = []
    for k in range(1, max_lag + 1):
        if len(y) <= k:
            out.append(None)
            continue
        a, b = y[:-k], y[k:]
        m = np.isfinite(a) & np.isfinite(b)
        usable = m.sum() > 10 and a[m].std() > 0 and b[m].std() > 0
        out.append(round(float(np.corrcoef(a[m], b[m])[0, 1]), 4) if usable else None)
    return out


def _stationarity(y: np.ndarray) -> dict[str, Any]:
    from statsmodels.tsa.stattools import adfuller, kpss

    if len(y) < MIN_TESTS or np.ptp(y) == 0:
        return {"skipped": f"needs {MIN_TESTS} days and a series that varies"}
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")  # KPSS warns when p is outside its table; bounds are noted
        adf, kp = adfuller(y, autolag="AIC"), kpss(y, regression="c", nlags="auto")
    return {
        "n": len(y),
        "adf": {"null": "the series has a unit root (non-stationary)", "statistic": round(adf[0], 3),
                "p": round(float(adf[1]), 4), "lags": int(adf[2]), "reject_5pct": bool(adf[1] < 0.05)},
        "kpss": {"null": "the series is level-stationary", "statistic": round(float(kp[0]), 3),
                 "p": round(float(kp[1]), 4), "p_range": "table bounds 0.01 to 0.10",
                 "lags": int(kp[2]), "reject_5pct": bool(kp[1] < 0.05)},
        "limits": "Both tests assume no structural break and use linearly interpolated gaps; "
                  "a regime shift or weekly seasonality can mislead either one.",
    }  # fmt: skip


def diagnose(h: History, ledger: Sequence[Revision], max_lag: int = 35) -> dict[str, Any]:
    from statsmodels.tsa.seasonal import STL
    from statsmodels.tsa.stattools import pacf

    y, n = h.values, len(h.values)
    dates = [h.start + timedelta(i) for i in range(n)]
    if np.isfinite(y).sum() < MIN_STL:
        return {"insufficient": f"needs {MIN_STL} observed days", "days": n}
    filled = _interpolated(y)
    stl = STL(filled, period=7, seasonal=21, robust=True).fit()
    spread = float(np.var(stl.resid + stl.seasonal))
    spread_t = float(np.var(stl.resid + stl.trend))
    mad = float(np.median(np.abs(stl.resid - np.median(stl.resid)))) * 1.4826
    z = (stl.resid - np.median(stl.resid)) / mad if mad > 0 else np.zeros(n)

    revisions: dict[Any, int] = {}
    for r in ledger:
        revisions[r.period] = max(revisions.get(r.period, 0), r.revision)
    # Calendar grid: one row per ISO week, one column per weekday.
    first = h.start - timedelta(h.start.weekday())
    weeks = (h.last - first).days // 7 + 1
    offset = h.start.weekday()
    value, status = np.full(weeks * 7, np.nan), np.full(weeks * 7, -1)
    value[offset : offset + n] = y
    status[offset : offset + n] = [
        0 if np.isnan(v) else 2 if revisions.get(d, 1) > 1 else 3 if c else 1
        for v, d, c in zip(y, dates, h.censored, strict=True)
    ]
    lags = min(max_lag, n // 2 - 1)
    ok = np.isfinite(y)
    hist, edges = np.histogram(y[ok], bins=min(20, max(5, int(np.sqrt(ok.sum())))))
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)
        window = np.lib.stride_tricks.sliding_window_view(np.append(np.full(27, np.nan), y), 28)
        rolling_mean, rolling_std = np.nanmean(window, 1), np.nanstd(window, 1)
    return {
        "days": n, "start": h.start, "end": h.last,
        "stl": {"trend": _clean(stl.trend, 1), "seasonal": _clean(stl.seasonal, 1),
                "resid": _clean(stl.resid, 1),
                "trend_strength": round(max(0.0, 1 - float(np.var(stl.resid)) / spread_t), 3) if spread_t else None,
                "seasonal_strength": round(max(0.0, 1 - float(np.var(stl.resid)) / spread), 3) if spread else None},
        "rolling": {"mean_28": _clean(rolling_mean, 1), "std_28": _clean(rolling_std, 1)},
        "acf": acf(y, lags),
        "pacf": _clean(pacf(filled, nlags=lags, method="ywm")[1:], 4) if np.ptp(filled) else [None] * lags,
        "white_noise_bound": round(1.96 / float(np.sqrt(n)), 4),
        "stationarity": _stationarity(filled),
        "histogram": {"edges": _clean(edges, 1), "counts": hist.tolist()},
        "outliers": [{"period": dates[i], "value": float(y[i]), "robust_z": round(float(z[i]), 1)}
                     for i in np.flatnonzero((np.abs(z) > 5) & ok)][:50],
        "calendar": {"first_monday": first, "value": np.array(_clean(value, 1), object).reshape(-1, 7).tolist(),
                     "status": status.reshape(-1, 7).tolist(),
                     "status_key": {"-1": "outside range", "0": "missing", "1": "reported", "2": "revised",
                                    "3": "sold out"}},
        "notes": ["STL, PACF and the unit-root tests use linear interpolation across missing days.",
                  "Outliers are STL residuals beyond 5 robust standard deviations; they are kept."],
    }  # fmt: skip

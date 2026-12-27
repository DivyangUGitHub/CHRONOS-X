"""Origin-relative features. For a row with anchor a (the last visible day) and target T,
every history read is at an index <= a, so no value after the origin can leak in.
Calendar fields of T are known in advance and therefore allowed."""

import warnings
from datetime import date

import numpy as np
from numpy.lib.stride_tricks import sliding_window_view

from chronos_x.chronos.interfaces import CovariateBook

FEATURE_VERSION = "2"  # bump whenever a column changes; recorded in every manifest

FEATURES = ("lead", "dow", "doy_sin", "doy_cos", "seasonal_1", "seasonal_2", "seasonal_3",
            "same_dow_mean", "mean_7", "mean_28", "std_7", "q90_28", "last", "seasonal_8", "std_28",
            "trend_7_28")  # fmt: skip


def _trailing(values: np.ndarray, w: int) -> np.ndarray:
    """Window of the last w values ending at each index (NaN-padded at the start)."""
    padded = np.concatenate([np.full(w - 1, np.nan), values])
    return sliding_window_view(padded, w)


def row_quantile(w: np.ndarray, q: float) -> np.ndarray:
    """np.nanquantile(w, q, axis=1) for many short rows, bit for bit, without its per-row loop."""
    x = np.sort(w, axis=1)  # NaN sorts last
    n = np.isfinite(x).sum(axis=1)
    pos = q * np.maximum(n - 1, 0)
    lo = np.floor(pos).astype(int)
    rows, t = np.arange(len(x)), pos - lo
    a, b = x[rows, lo], x[rows, np.minimum(lo + 1, np.maximum(n - 1, 0))]
    return np.where(t >= 0.5, b - (b - a) * (1 - t), a + (b - a) * t)


def feature_matrix(
    values: np.ndarray, start: date, anchors: np.ndarray, targets: np.ndarray,
    exog: CovariateBook | None = None,
) -> np.ndarray:  # fmt: skip
    anchors, targets = np.asarray(anchors, int), np.asarray(targets, int)
    assert (targets > anchors).all(), "targets must be after their anchors"
    assert anchors.max(initial=-1) < len(values)
    lead = targets - anchors
    k = np.ceil(lead / 7).astype(int)
    lag_idx = targets[:, None] - 7 * (k[:, None] + np.arange(4))  # all <= anchor by construction
    padded = np.append(values, np.nan)  # index -1 -> NaN for lags before the series start
    lags = padded[np.where(lag_idx >= 0, lag_idx, -1)]
    eighth = targets - 7 * (k + 7)
    w7, w28 = _trailing(values, 7)[anchors], _trailing(values, 28)[anchors]
    base = np.datetime64(start)
    t = base + targets.astype("timedelta64[D]")
    dow = (t.astype("datetime64[D]").view("int64") - 4) % 7  # 1970-01-01 was a Thursday
    doy = (t - t.astype("datetime64[Y]")).astype(int) + 1
    ang = 2 * np.pi * doy / 365.25
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)  # all-NaN windows -> NaN, by design
        cols = [lead, dow, np.sin(ang), np.cos(ang), lags[:, 0], lags[:, 1], lags[:, 2],
                np.nanmean(lags, 1), np.nanmean(w7, 1), np.nanmean(w28, 1), np.nanstd(w7, 1),
                row_quantile(w28, 0.9), values[anchors],
                padded[np.where(eighth >= 0, eighth, -1)], np.nanstd(w28, 1),
                np.nanmean(w7, 1) - np.nanmean(w28, 1)]  # fmt: skip
    if exog is not None:
        cols.extend(exog.matrix(start, anchors, targets).T)
    return np.column_stack(cols).astype(float)


def feature_row(values: np.ndarray, start: date, anchor: int, target: int) -> list[float]:
    # Only the prefix up to the anchor is passed, making the no-leak guarantee structural.
    return feature_matrix(values[: anchor + 1], start, np.array([anchor]), np.array([target]))[
        0
    ].tolist()

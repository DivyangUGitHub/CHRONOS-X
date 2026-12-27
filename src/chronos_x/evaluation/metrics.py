"""Point and probabilistic forecast metrics. Undefined values are None, never 0 or inf."""

import numpy as np


def _q(levels: tuple[float, ...], level: float) -> int:
    return levels.index(level)


def pinball(y: np.ndarray, q: np.ndarray, levels: tuple[float, ...]) -> float:
    tau = np.asarray(levels)
    diff = y[:, None] - q
    return float(np.mean(np.maximum(tau * diff, (tau - 1) * diff)))


def interval_score(y: np.ndarray, lo: np.ndarray, hi: np.ndarray, alpha: float) -> np.ndarray:
    """Gneiting & Raftery (2007) interval score for a central (1 - alpha) interval."""
    return (hi - lo) + (2 / alpha) * (lo - y) * (y < lo) + (2 / alpha) * (y - hi) * (y > hi)


def weighted_interval_score(y: np.ndarray, q: np.ndarray, levels: tuple[float, ...]) -> float:
    """WIS over the symmetric pairs present in `levels` plus the median (Bracher et al. 2021)."""
    med = q[:, _q(levels, 0.5)]
    total, pairs = 0.5 * np.abs(y - med), 0
    for lo_level in [lv for lv in levels if lv < 0.5]:
        hi_level = round(1 - lo_level, 10)
        if hi_level in levels:
            a = 2 * lo_level
            total = total + a / 2 * interval_score(y, q[:, _q(levels, lo_level)],
                                                   q[:, _q(levels, hi_level)], a)  # fmt: skip
            pairs += 1
    return float(np.mean(total / (pairs + 0.5)))


def evaluate(
    y: np.ndarray, q: np.ndarray, levels: tuple[float, ...], scale: np.ndarray
) -> dict[str, float | None]:
    """y: actuals (n,), q: quantiles (n, len(levels)), scale: per-row in-fold MASE scale."""
    n = len(y)
    if n == 0:
        return {}
    e = y - q[:, _q(levels, 0.5)]
    denom = float(np.sum(np.abs(y)))
    ok = scale > 0
    out: dict[str, float | None] = {
        "mae": float(np.mean(np.abs(e))),
        "rmse": float(np.sqrt(np.mean(e**2))),
        "bias": float(np.mean(-e)),  # positive = over-forecast
        "wape": float(np.sum(np.abs(e)) / denom) if denom > 0 else None,
        "mase": float(np.mean(np.abs(e[ok]) / scale[ok])) if ok.any() else None,
        "pinball": pinball(y, q, levels),
        "wis": weighted_interval_score(y, q, levels),
    }
    for lo, hi, name in ((0.1, 0.9, "80"), (0.05, 0.95, "90")):
        if lo in levels and hi in levels:
            a, b = q[:, _q(levels, lo)], q[:, _q(levels, hi)]
            out[f"coverage_{name}"] = float(np.mean((y >= a) & (y <= b)))
            out[f"width_{name}"] = float(np.mean(b - a))
    return out


def seasonal_scale(labels: np.ndarray, season: int = 7) -> float:
    """In-sample MAE of the seasonal naive on the training history (MASE denominator)."""
    d = np.abs(labels[season:] - labels[:-season])
    d = d[~np.isnan(d)]
    return float(np.mean(d)) if len(d) else 0.0

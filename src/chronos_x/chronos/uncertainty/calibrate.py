"""Conformalized quantile regression (Romano, Patterson & Candès, 2019), applied per central interval.

For a nominal (lo, hi) pair the nonconformity score is s = max(q_lo - y, y - q_hi). With n scores the
interval is widened (or narrowed, if s is mostly negative) by the ceil((1 - a)(1 + 1/n))-th empirical
quantile of s, where a = 1 - (hi - lo). Exchangeability does not hold for drifting time series, so this
gives no coverage guarantee here: we report observed coverage only. The median is left unchanged.
"""

from dataclasses import dataclass

import numpy as np

from chronos_x.chronos.interfaces import tidy_quantiles

MIN_SCORES = 10


@dataclass(frozen=True)
class Calibration:
    offsets: dict[tuple[float, float], float]
    n: int

    def apply(self, q: np.ndarray, levels: tuple[float, ...]) -> np.ndarray:
        out = np.array(q, float, copy=True)
        for (lo, hi), d in self.offsets.items():
            out[..., levels.index(lo)] -= d
            out[..., levels.index(hi)] += d
        return tidy_quantiles(out)


def pairs(levels: tuple[float, ...]) -> list[tuple[float, float]]:
    return [(lo, round(1 - lo, 10)) for lo in levels if lo < 0.5 and round(1 - lo, 10) in levels]


def fit_cqr(y: np.ndarray, q: np.ndarray, levels: tuple[float, ...]) -> Calibration | None:
    """None when fewer than MIN_SCORES matured labels are available (caller falls back to raw)."""
    n = len(y)
    if n < MIN_SCORES:
        return None
    offsets = {}
    for lo, hi in pairs(levels):
        s = np.maximum(q[:, levels.index(lo)] - y, y - q[:, levels.index(hi)])
        level = min(1.0, (hi - lo) * (1 + 1 / n))
        offsets[(lo, hi)] = float(np.quantile(s, level, method="higher"))
    return Calibration(offsets, n)

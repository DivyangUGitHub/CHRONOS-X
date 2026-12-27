"""Drift statistics on ordered, matured losses and on input windows. No labels are assumed: a day
without a matured label contributes nothing and is counted separately."""

import math
from dataclasses import dataclass

import numpy as np


@dataclass
class PageHinkley:
    """One-sided test for an increase in the mean (Page, 1954)."""

    threshold: float
    delta: float = 0.05
    n: int = 0
    mean: float = 0.0
    total: float = 0.0
    low: float = 0.0

    def update(self, x: float) -> bool:
        self.n += 1
        self.mean += (x - self.mean) / self.n
        self.total += x - self.mean - self.delta
        self.low = min(self.low, self.total)
        return self.statistic > self.threshold

    @property
    def statistic(self) -> float:
        return self.total - self.low


def calibrate_page_hinkley(
    stable: np.ndarray, delta: float, false_alarm: float, horizon: int, block: int = 7,
    samples: int = 2000, seed: int = 42,
) -> float:  # fmt: skip
    """Threshold whose alarm probability over `horizon` steps is about `false_alarm` when losses keep
    behaving like the stable reference (moving-block bootstrap, which preserves weekly dependence).
    Every replicate also redraws the reference, because the running mean starts from an estimate."""
    n = len(stable)
    if n < 2 * block:
        raise ValueError(f"needs {2 * block} stable losses")
    rng = np.random.default_rng(seed)
    size = n + horizon
    starts = rng.integers(0, n - block + 1, (samples, size // block + 1))
    x = stable[(starts[:, :, None] + np.arange(block)).reshape(samples, -1)[:, :size]]
    mean = np.cumsum(x, axis=1) / np.arange(1, size + 1)
    total = np.cumsum((x - mean - delta)[:, n:], axis=1)
    low = np.minimum(np.minimum.accumulate(total, axis=1), 0)
    return float(np.quantile((total - low).max(axis=1), 1 - false_alarm))


class Adwin:
    """ADWIN (Bifet & Gavaldà, 2007), exact version: every split of the window is tested.

    Cost is linear per update, which is fine for daily data. The bound needs a known range, so losses
    are clipped to [0, `scale`]; three times the seasonal-naive error is already a failed day.
    """

    def __init__(self, delta: float = 0.002, scale: float = 3.0, min_side: int = 7):
        self.delta, self.scale, self.min_side = delta, scale, min_side
        self.window: list[float] = []

    def update(self, x: float) -> bool:
        """True when the window was cut and its mean has gone up."""
        self.window.append(min(max(x, 0.0), self.scale) / self.scale)
        rose = False
        while True:
            w = np.asarray(self.window)
            n = len(w)
            if n < 2 * self.min_side:
                return rose
            k = np.arange(self.min_side, n - self.min_side + 1)
            head = np.cumsum(w)[k - 1]
            left, right = head / k, (w.sum() - head) / (n - k)
            m = 1 / (1 / k + 1 / (n - k))
            log = math.log(2 * n / self.delta)
            eps = np.sqrt(2 / m * w.var() * log) + 2 / (3 * m) * log
            gap = np.abs(left - right) - eps
            j = int(np.argmax(gap))
            if gap[j] <= 0:
                return rose
            rose = rose or right[j] > left[j]
            self.window = self.window[int(k[j]) :]


def psi(reference: np.ndarray, current: np.ndarray, bins: int = 8) -> float:
    """Population stability index on reference quantile bins, with half-count smoothing."""
    edges = np.unique(np.quantile(reference, np.linspace(0, 1, bins + 1)[1:-1]))
    r = np.bincount(np.searchsorted(edges, reference, "right"), minlength=len(edges) + 1) + 0.5
    c = np.bincount(np.searchsorted(edges, current, "right"), minlength=len(edges) + 1) + 0.5
    r, c = r / r.sum(), c / c.sum()
    return float(((c - r) * np.log(c / r)).sum())


def psi_threshold(reference: np.ndarray, size: int, floor: float, seed: int = 42) -> float:
    """PSI is inflated in small windows; use the larger of `floor` and its own 99% null quantile."""
    rng = np.random.default_rng(seed)
    null = [psi(reference, rng.choice(reference, size)) for _ in range(300)]
    return max(floor, float(np.quantile(null, 0.99)))

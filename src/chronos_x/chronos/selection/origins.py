"""Rolling-origin backtest over true point-in-time snapshots.

Each origin rebuilds history from the ledger as it was visible at that origin, so revisions
that arrived later cannot leak into features or training labels. Actuals are the values
visible at the evaluation cutoff; missing or censored actuals are excluded and counted.
"""

import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta

import numpy as np

from chronos_x.chronos.interfaces import CovariateBook, Forecaster, History
from chronos_x.chronos.uncertainty.calibrate import fit_cqr
from chronos_x.core.clock import origin_instant
from chronos_x.evaluation.metrics import seasonal_scale
from chronos_x.ingestion.revisions import Revision, latest_as_of


def history_as_of(
    ledger: Sequence[Revision], cutoff: datetime, exog: CovariateBook | None = None
) -> History:
    pts = latest_as_of(ledger, cutoff)
    return History.from_points({p: (r.value, r.censored) for (_, p), r in pts.items()}, exog)  # type: ignore[misc]


def rolling_origins(cutoff_date: date, horizon: int, n: int, step: int = 7) -> list[date]:
    """Expanding-window origins whose full horizon has matured by cutoff_date - 1."""
    last_origin = cutoff_date - timedelta(horizon + 2)
    return sorted(last_origin - timedelta(step * i) for i in range(n))


@dataclass
class FoldRows:
    model: str
    origin: date
    targets: list[date]
    leads: list[int]
    y: np.ndarray
    q: np.ndarray
    scale: float
    excluded: int


def backtest(
    ledger: Sequence[Revision],
    cutoff: datetime,
    origins: list[date],
    horizon: int,
    models: dict[str, Callable[[], Forecaster]],
    levels: tuple[float, ...],
    on_fold: Callable[[str], None] = lambda _: None,
    exog: CovariateBook | None = None,
    seconds: dict[str, float] | None = None,
    window: int | None = None,
) -> tuple[list[FoldRows], list[str]]:
    final = latest_as_of(ledger, cutoff)
    actual = {p: (r.value, r.censored) for (_, p), r in final.items()}
    folds, failures = [], []
    for o in origins:
        hist = history_as_of(ledger, origin_instant(o), exog)
        if window:  # sliding instead of expanding training history
            hist = hist.recent(window)
        targets = [o + timedelta(h) for h in range(1, horizon + 1)]
        keep = [t for t in targets if t in actual and not actual[t][1]]
        if not keep:
            continue
        y = np.array([actual[t][0] for t in keep], float)
        for name, make in models.items():
            m = make()
            t0 = time.perf_counter()
            try:
                m.fit(hist, max_lead=(keep[-1] - hist.last).days)
                q = m.predict(keep, levels)
            except ValueError as e:
                failures.append(f"{name} @ {o}: {e}")
                continue
            finally:
                if seconds is not None:
                    seconds[name] = seconds.get(name, 0.0) + time.perf_counter() - t0
            folds.append(FoldRows(name, o, keep, [(t - o).days for t in keep], y, q,
                                  seasonal_scale(hist.labels()), len(targets) - len(keep)))  # fmt: skip
        on_fold(f"origin {o} evaluated")
    return folds, failures


def matured_labels(
    ledger: Sequence[Revision], fold: FoldRows, origin: date
) -> tuple[np.ndarray, np.ndarray]:
    """Labels of an earlier fold as they were visible at `origin`, and the mask of usable rows."""
    seen = latest_as_of(ledger, origin_instant(origin))
    vis = {p: r for (_, p), r in seen.items()}
    keep = np.array([t in vis and not vis[t].censored for t in fold.targets])
    y = np.array([vis[t].value for t, k in zip(fold.targets, keep, strict=True) if k], float)
    return y, keep


def calibrate_folds(
    ledger: Sequence[Revision], folds: list[FoldRows], levels: tuple[float, ...]
) -> tuple[list[FoldRows], int]:
    """Rolling CQR: fold i is calibrated only with earlier folds' targets whose labels were already
    visible (as revised by then) at fold i's origin. Returns calibrated folds and the fallback count."""
    out, fallbacks = [], 0
    for model in dict.fromkeys(f.model for f in folds):
        fs = sorted((f for f in folds if f.model == model), key=lambda f: f.origin)
        for i, f in enumerate(fs):
            past = [(g, *matured_labels(ledger, g, f.origin)) for g in fs[:i]]
            cal = (
                fit_cqr(np.concatenate([y for _, y, _ in past]),
                        np.vstack([g.q[keep] for g, _, keep in past]), levels)
                if past else None
            )  # fmt: skip
            fallbacks += cal is None
            out.append(replace(f, model=f"{model}+cqr", q=cal.apply(f.q, levels) if cal else f.q))
    return out, fallbacks

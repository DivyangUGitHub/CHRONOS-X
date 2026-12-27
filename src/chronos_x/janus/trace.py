"""Point-in-time replay of a fitted model: what it would have forecast on each evening, joined to
labels in the order they matured. Parameters stay fixed; only the visible history moves."""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta

import numpy as np

from chronos_x.chronos.interfaces import CovariateBook, Forecaster
from chronos_x.chronos.selection.origins import history_as_of
from chronos_x.chronos.uncertainty.calibrate import Calibration
from chronos_x.core.clock import origin_instant
from chronos_x.evaluation.metrics import seasonal_scale, weighted_interval_score
from chronos_x.ingestion.revisions import Revision

LEVELS = (0.05, 0.1, 0.25, 0.5, 0.75, 0.9, 0.95)


@dataclass(frozen=True)
class Scored:
    series: str
    origin: date
    target: date
    lead: int
    status: str  # ok | missing | censored
    matured_at: datetime | None
    y: float | None  # first visible report
    restated: float | None  # latest revision visible at the cutoff
    median: float
    scaled_error: float | None
    scaled_wis: float | None
    covered_80: bool | None


def trace(
    series: str, model: Forecaster, ledger: Sequence[Revision], exog: CovariateBook | None,
    origins: Sequence[date], cutoff: datetime, scale: float, leads: Sequence[int] = (1,),
    calibration: Calibration | None = None,
) -> list[Scored]:  # fmt: skip
    """`scale` is fixed by the caller (the champion's training-window seasonal error), so losses of
    different models on the same day are comparable."""
    first: dict[date, Revision] = {}
    final: dict[date, Revision] = {}
    for r in ledger:
        if r.visible_at > cutoff:
            continue
        if r.period not in first or r.revision < first[r.period].revision:
            first[r.period] = r
        if r.period not in final or r.revision > final[r.period].revision:
            final[r.period] = r
    out: list[Scored] = []
    for o in origins:
        model.rebase(history_as_of(ledger, origin_instant(o), exog))
        targets = [o + timedelta(k) for k in leads]
        q = model.predict(targets, LEVELS)
        if calibration:
            q = calibration.apply(q, LEVELS)
        for t, lead, row in zip(targets, leads, q, strict=True):
            seen = first.get(t)
            median = float(row[LEVELS.index(0.5)])
            if seen is None or seen.value is None:
                out.append(Scored(series, o, t, lead, "missing", None, None, None, median, None, None, None))  # fmt: skip
                continue
            if seen.censored:
                out.append(Scored(series, o, t, lead, "censored", seen.visible_at, seen.value, final[t].value,
                                  median, None, None, None))  # fmt: skip
                continue
            wis = weighted_interval_score(np.array([seen.value]), row[None, :], LEVELS)
            covered = row[LEVELS.index(0.1)] <= seen.value <= row[LEVELS.index(0.9)]
            out.append(Scored(series, o, t, lead, "ok", seen.visible_at, seen.value, final[t].value, median,
                              abs(seen.value - median) / scale, wis / scale, bool(covered)))  # fmt: skip
    return out


def stable_scale(labels: np.ndarray) -> float:
    return seasonal_scale(labels) or 1.0


def daily_mean(rows: Sequence[Scored], field: str = "scaled_error") -> list[tuple[date, float]]:
    """Mean loss over series per target day, in the order the day's last label matured."""
    days: dict[date, list[Scored]] = {}
    for r in rows:
        if r.status == "ok":
            days.setdefault(r.target, []).append(r)
    ordered = sorted(days.items(), key=lambda kv: (max(r.matured_at for r in kv[1]), kv[0]))  # type: ignore[type-var]
    return [(d, float(np.mean([getattr(r, field) for r in rs]))) for d, rs in ordered]

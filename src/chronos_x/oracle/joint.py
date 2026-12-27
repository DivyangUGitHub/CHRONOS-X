"""Joint demand paths for a stored forecast, rebuilt deterministically from its frozen snapshot."""

import uuid
from datetime import date
from typing import Any

import numpy as np
from sqlalchemy import select
from sqlalchemy.orm import Session

from chronos_x.chronos.interfaces import History
from chronos_x.chronos.uncertainty.scenarios import dependence_blocks, sample_paths, summing_matrix
from chronos_x.core.errors import ApiError
from chronos_x.db import repositories as repo
from chronos_x.db.models import Forecast, Run, Series


def joint_paths(
    s: Session, tenant_id: uuid.UUID, run: Run, model: str, n: int
) -> tuple[list[Series], list[date], tuple[float, ...], np.ndarray, np.ndarray]:
    """(series, dates, levels, quantiles[site, day, level], paths[n, site, day])."""
    rows = s.execute(select(Forecast.series_id, Forecast.target_date, Forecast.quantile, Forecast.value)
                     .where(Forecast.tenant_id == tenant_id, Forecast.run_id == run.id, Forecast.model == model)
                     .order_by(Forecast.target_date, Forecast.quantile)).all()  # fmt: skip
    if not rows:
        raise ApiError(422, "no_forecast", f"this run has no forecast from {model!r}")
    ids = {r[0] for r in rows}
    series = list(s.scalars(select(Series).where(Series.id.in_(ids)).order_by(Series.key)))
    dates, levels = sorted({r[1] for r in rows}), tuple(sorted({r[2] for r in rows}))
    q = np.empty((len(series), len(dates), len(levels)))
    at = {x.id: i for i, x in enumerate(series)}
    for sid, d, lv, v in rows:
        q[at[sid], dates.index(d), levels.index(lv)] = v
    snap = uuid.UUID(run.params["snapshot_id"])
    histories = [
        History.from_points({p: (v, c) for (_, p), (_, v, c, _) in
                             repo.snapshot_points(s, tenant_id, snap, x.id).items()})
        for x in series
    ]  # fmt: skip
    try:
        paths = sample_paths(q, levels, dependence_blocks(histories, len(dates)), n, int(run.params["seed"]))  # fmt: skip
    except ValueError as e:
        raise ApiError(422, "insufficient_overlap", str(e)) from None
    return series, dates, levels, q, paths


def hierarchy(s: Session, tenant_id: uuid.UUID, run: Run, model: str) -> dict[str, Any]:
    """Total and region quantiles from bottom-up paths, beside the naive sum of marginal quantiles."""
    series, dates, levels, q, paths = joint_paths(s, tenant_id, run, model, 2000)
    matrix, names = summing_matrix([x.dimensions.get("region", "all") for x in series])
    nodes = np.einsum("ks,nsh->nkh", matrix, paths)[:, : len(names)]
    out = []
    for i, name in enumerate(names):
        qs = np.quantile(nodes[:, i], levels, axis=0)
        naive = np.einsum("s,shl->hl", matrix[i], q)
        out.append({"node": name, "rows": [
            {"target_date": d, "q": {f"{lv:g}": round(float(qs[k, h]), 1) for k, lv in enumerate(levels)},
             "sum_of_marginals": {f"{lv:g}": round(float(naive[h, k]), 1) for k, lv in enumerate(levels)}}
            for h, d in enumerate(dates)]})  # fmt: skip
    return {"run_id": str(run.id), "model": model, "paths": len(paths), "nodes": out,
            "sites": [{"key": x.key, "region": x.dimensions.get("region", "all")} for x in series],
            "method": "bottom-up sums of Schaake-shuffled joint paths; marginal quantiles do not add"}  # fmt: skip

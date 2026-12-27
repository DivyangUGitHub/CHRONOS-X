"""Worker jobs of the decision laboratory: policy comparison and simulated experiments."""

import uuid
from collections.abc import Callable
from datetime import timedelta
from typing import Any

import numpy as np
from sqlalchemy import select
from sqlalchemy.orm import Session

from chronos_x.chronos.interfaces import QUANTILES
from chronos_x.chronos.registry import models as model_registry
from chronos_x.chronos.selection.origins import history_as_of, rolling_origins
from chronos_x.chronos.statistical.naive import SeasonalNaive
from chronos_x.chronos.uncertainty.scenarios import dependence_blocks, sample_paths
from chronos_x.core.clock import origin_instant
from chronos_x.db.models import SimTruth, Snapshot
from chronos_x.janus.jobs import JobOutput, _load
from chronos_x.janus.promotion import block_bootstrap
from chronos_x.oracle.experiments import Design, run
from chronos_x.oracle.policies import Case, compare


def experiment_job(
    s: Session, run_id: uuid.UUID, tenant_id: uuid.UUID, params: dict[str, Any],
    progress: Callable[[str], None], check_cancel: Callable[[], None],
) -> JobOutput:  # fmt: skip
    progress("design frozen; simulating randomized kitchen clusters")
    out = run(Design(**params["design"]))
    progress(f"analysis finished: {out['decision']}")
    return JobOutput(out)


def policy_job(
    s: Session, run_id: uuid.UUID, tenant_id: uuid.UUID, params: dict[str, Any],
    progress: Callable[[str], None], check_cancel: Callable[[], None],
) -> JobOutput:  # fmt: skip
    """Cross forecast models with policies on identical held-out days (simulated latent demand)."""
    snap = s.get(Snapshot, uuid.UUID(params["snapshot_id"]))
    if snap is None:
        raise ValueError("snapshot not found")
    data = _load(s, tenant_id, snap.cutoff)
    truth = {(sid, d): v for sid, d, v in s.execute(
        select(SimTruth.series_id, SimTruth.period, SimTruth.latent_demand)
        .where(SimTruth.tenant_id == tenant_id))}  # fmt: skip
    data = [d for d in data if any(sid == d.series.id for sid, _ in truth)]
    if not data:
        raise ValueError("policy comparison needs simulated latent demand")
    registry, horizon = model_registry("local"), 7
    origins = rolling_origins(snap.cutoff.date(), horizon, int(params["backtest_origins"]))
    seed, cases, skipped = int(params["seed"]), [], 0
    for o in origins:
        check_cancel()
        progress(f"origin {o}: fitting {len(params['models'])} models for {len(data)} sites")
        hist = [history_as_of(d.ledger, origin_instant(o), d.exog) for d in data]
        targets = [o + timedelta(i) for i in range(1, horizon + 1)]
        blocks = dependence_blocks(hist, horizon)
        q: dict[str, np.ndarray] = {}
        for name in params["models"]:
            rows = []
            for h in hist:
                m = registry[name](seed)
                m.fit(h, (targets[-1] - h.last).days)
                rows.append(m.predict(targets, QUANTILES))
            q[name] = np.stack(rows)
        paths = {k: sample_paths(v, QUANTILES, blocks, 100, seed) for k, v in q.items()}
        naive = []
        for h in hist:
            sn = SeasonalNaive()
            sn.fit(h, horizon + 7)
            naive.append([sn.point(t) for t in targets])
        for j, t in enumerate(targets):
            if any((d.series.id, t) not in truth for d in data):
                skipped += 1
                continue
            fixed = []
            for h in hist:
                same = h.values[h.index(t) % 7 :: 7][-8:]
                fixed.append(1.1 * float(np.nanmean(same)))
            cases.append(Case(np.array([truth[d.series.id, t] for d in data]), np.array(fixed),
                              np.array([n[j] for n in naive]), {k: v[:, j] for k, v in q.items()},
                              {k: v[:, :, j] for k, v in paths.items()}))  # fmt: skip
    table = compare(cases, QUANTILES, params["shortage_cost"], params["excess_cost"], params["capacity"])  # fmt: skip
    reference = np.array(next(r["daily_loss"] for r in table if r["policy"] == "fixed_rule"))
    for r in table:
        loss = np.array(r.pop("daily_loss"))
        if len(loss) == len(reference):
            lo, hi = block_bootstrap(loss - reference, 7, 2000)
            r["vs_fixed_rule"] = {"mean": round(float((loss - reference).mean()), 1),
                                  "low": round(lo, 1), "high": round(hi, 1)}  # fmt: skip
    table.sort(key=lambda r: r["mean_loss"])  # type: ignore[arg-type,return-value]
    return JobOutput({"label": "SIMULATION: scored on hidden latent demand", "table": table,
                      "days": len(cases), "skipped_days": skipped, "sites": [d.series.key for d in data],
                      "origins": [o.isoformat() for o in origins], "capacity": params["capacity"],
                      "shortage_cost": params["shortage_cost"], "excess_cost": params["excess_cost"],
                      "interval": "95% moving-block bootstrap over days, block 7"})  # fmt: skip

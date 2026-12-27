"""Job bodies. Pure computation over data loaded for the leased run's tenant; results are
returned, not written, so the caller can register them atomically under the fencing check."""

import time
import uuid
from collections.abc import Callable
from datetime import timedelta
from functools import partial
from typing import Any

import numpy as np
from sqlalchemy import select
from sqlalchemy.orm import Session

from chronos_x.chronos.interfaces import History
from chronos_x.chronos.registry import MODEL_NAMES
from chronos_x.chronos.registry import models as model_registry
from chronos_x.chronos.selection.ensemble import KINDS, Combiner, ensemble_folds
from chronos_x.chronos.selection.origins import FoldRows, backtest, calibrate_folds, rolling_origins
from chronos_x.chronos.uncertainty.calibrate import fit_cqr
from chronos_x.db import repositories as repo
from chronos_x.db.models import Forecast, ModelVersion, RunMetric, Series, Snapshot
from chronos_x.evaluation.metrics import evaluate
from chronos_x.features.lags import FEATURE_VERSION
from chronos_x.janus.jobs import (
    JobOutput,
    artifact_path,
    calibrations,
    challenger_job,
    monitor_job,
)
from chronos_x.mlops.artifacts import load_bundle, read_manifest
from chronos_x.observability.resources import peak_memory_mb
from chronos_x.oracle.jobs import experiment_job, policy_job

MODELS = MODEL_NAMES
DEFAULT_MODELS = ["seasonal_naive", "gbt_quantile"]


class Cancelled(Exception):
    pass


def _metric_rows(
    tenant_id, run_id, series_id, model, folds: list[FoldRows], levels
) -> tuple[list[RunMetric], dict[str, Any]]:  # type: ignore[no-untyped-def]  # noqa: E501
    y = np.concatenate([f.y for f in folds])
    q = np.vstack([f.q for f in folds])
    scale = np.concatenate([np.full(len(f.y), f.scale) for f in folds])
    leads = np.concatenate([f.leads for f in folds])
    overall = evaluate(y, q, levels, scale)
    rows = [RunMetric(tenant_id=tenant_id, run_id=run_id, series_id=series_id, model=model,
                      lead=None, metric=k, value=v, n=len(y)) for k, v in overall.items()]  # fmt: skip
    for lead in np.unique(leads):
        m = leads == lead
        for k, v in evaluate(y[m], q[m], levels, scale[m]).items():
            if k in ("mae", "coverage_80", "pinball"):
                rows.append(RunMetric(tenant_id=tenant_id, run_id=run_id, series_id=series_id,
                                      model=model, lead=int(lead), metric=k, value=v,
                                      n=int(m.sum())))  # fmt: skip
    return rows, overall


def _fold_rows(key: str, folds: list[FoldRows], levels: tuple[float, ...]) -> list[dict[str, Any]]:
    mid = levels.index(0.5)
    ends = [levels.index(x) if x in levels else None for x in (0.1, 0.9)]
    out = []
    for f in folds:
        lo, hi = (f.q[:, i].round(1).tolist() if i is not None else None for i in ends)
        out.append({"series": key, "model": f.model, "origin": f.origin.isoformat(), "leads": f.leads,
                    "targets": [t.isoformat() for t in f.targets], "actual": f.y.tolist(),
                    "p50": f.q[:, mid].round(1).tolist(), "p10": lo, "p90": hi,
                    "excluded": f.excluded})  # fmt: skip
    return out


def forecast_job(
    s: Session, run_id: uuid.UUID, tenant_id: uuid.UUID, params: dict[str, Any],
    progress: Callable[[str], None], check_cancel: Callable[[], None], final_forecast: bool = True,
) -> JobOutput:  # fmt: skip
    snap = s.get(Snapshot, uuid.UUID(params["snapshot_id"]))
    if snap is None or snap.tenant_id != tenant_id:
        raise ValueError("snapshot not found")
    levels = tuple(params["quantiles"])
    horizon, seed = int(params["horizon_days"]), int(params["seed"])
    registry = model_registry(params.get("budget", "local"))
    models = {m: registry[m] for m in params["models"]}
    window = params.get("window_days")
    blends = KINDS if params.get("ensembles") and len(models) > 1 else ()
    names = [*models, *blends]
    origin = snap.cutoff.date()
    targets = [origin + timedelta(h) for h in range(1, horizon + 1)]
    bt_origins = rolling_origins(origin, horizon, int(params["backtest_origins"]))

    series = s.scalars(select(Series).where(Series.tenant_id == tenant_id,
                                            Series.id.in_([uuid.UUID(x) for x in params["series_ids"]]))).all()  # fmt: skip
    if len(series) != len(params["series_ids"]):
        raise ValueError("unknown series in request")
    out = JobOutput({"origin": origin.isoformat(), "snapshot_digest": snap.digest, "horizon_days": horizon,
                     "backtest_origins": [o.isoformat() for o in bt_origins], "quantiles": list(levels),
                     "series": {}, "models": {}, "failures": [], "notes": [], "seed": seed,
                     "feature_version": FEATURE_VERSION, "training_window_days": window})  # fmt: skip
    pooled: dict[str, list[FoldRows]] = {k: [] for m in names for k in (m, f"{m}+cqr")}
    timings: dict[str, float] = dict.fromkeys(models, 0.0)
    bt_seconds: dict[str, float] = {}
    out.result["ensemble_weights"] = {}
    champion_bundle, champion_cal = {}, {}
    if final_forecast and params.get("champion_id"):
        version = s.get(ModelVersion, uuid.UUID(params["champion_id"]))
        if version is None:
            raise ValueError("champion version not found")
        path = artifact_path(version.artifact_key)
        champion_bundle = load_bundle(path, params["champion_digest"])
        champion_cal = calibrations(read_manifest(path))
        out.result["champion"] = {"version": version.number, "model": version.model, "digest": version.artifact_digest}  # fmt: skip
    for ser in series:
        check_cancel()
        exog = repo.covariate_book(s, tenant_id, ser.id, snap.cutoff)
        led = repo.ledger(s, tenant_id, ser.id, snap.cutoff)
        progress(f"{ser.key}: backtesting {len(models)} models on {len(bt_origins)} origins")
        t0 = time.perf_counter()
        folds, fails = backtest(led, snap.cutoff, bt_origins, horizon,
                                {m: partial(f, seed) for m, f in models.items()}, levels, exog=exog,
                                seconds=bt_seconds, window=window)  # fmt: skip
        out.result["failures"] += [f"{ser.key}: {x}" for x in fails]
        combiner: Combiner | None = None
        if blends:
            blend_folds, combiner, thin = ensemble_folds(led, folds, levels)
            folds += blend_folds
            if thin:
                out.result["notes"].append(f"{ser.key}: {thin} fold(s) used equal ensemble weights")
        cal_folds, fallbacks = calibrate_folds(led, folds, levels)
        out.result["calibration_fallback_folds"] = (
            out.result.get("calibration_fallback_folds", 0) + fallbacks
        )
        final_cal = {m: fit_cqr(np.concatenate([f.y for f in folds if f.model == m]),
                                np.vstack([f.q for f in folds if f.model == m]), levels)
                     for m in names if any(f.model == m for f in folds)}  # fmt: skip
        folds = folds + cal_folds
        per_series: dict[str, Any] = {}
        for m in [*names, *(f"{m}+cqr" for m in names)]:
            fm = [f for f in folds if f.model == m]
            pooled[m] += fm
            if fm:
                rows, overall = _metric_rows(tenant_id, run_id, ser.id, m, fm, levels)
                out.rows += rows
                per_series[m] = {k: overall[k] for k in ("mae", "wis", "coverage_80")} | {
                    "n": int(sum(len(f.y) for f in fm)),
                    "excluded": sum(f.excluded for f in fm),
                }
        if not final_forecast:
            out.result.setdefault("folds", []).extend(_fold_rows(ser.key, folds, levels))
            out.result["series"][ser.key] = per_series
            continue
        check_cancel()
        pts = repo.snapshot_points(s, tenant_id, snap.id, ser.id)
        hist = History.from_points({p: (v, c) for (_, p), (_, v, c, _) in pts.items()}, exog)
        if window:
            hist = hist.recent(window)
        if hist.last >= targets[0]:
            raise ValueError(f"{ser.key}: snapshot contains a target date")
        progress(f"{ser.key}: fitting final models on {len(pts)} visible days to {hist.last}")
        final: dict[str, np.ndarray] = {}
        for m, make in models.items():
            model = make(seed)
            t1 = time.perf_counter()
            try:
                model.fit(hist, max_lead=(targets[-1] - hist.last).days)
                final[m] = model.predict(targets, levels)
            except ValueError as e:
                out.result["failures"].append(f"{ser.key}: {m} final fit: {e}")
            timings[m] += time.perf_counter() - t1
            out.result["notes"] += [f"{ser.key}/{m}: {n}" for n in model.notes]
            check_cancel()
        if not final:
            raise ValueError(f"{ser.key}: every model failed; see failures")
        if combiner and all(m in final for m in combiner.members):
            stack = np.stack([final[m] for m in combiner.members])
            leads = [(t - origin).days for t in targets]
            final |= {k: combiner.apply(k, stack, leads) for k in blends}
            out.result["ensemble_weights"][ser.key] = dict(
                zip(combiner.members, combiner.weights.round(3).tolist(), strict=True))  # fmt: skip
        if ser.key in champion_bundle:
            approved = champion_bundle[ser.key]
            approved.rebase(hist)
            cq = approved.predict(targets, levels)
            if ser.key in champion_cal:
                cq = champion_cal[ser.key].apply(cq, levels)
            final["champion"] = cq
        for m, q in final.items():
            variants = {m: q}
            if m == "champion":
                pass  # already carries the calibration it was approved with
            elif (cal := final_cal.get(m)) is not None:
                variants[f"{m}+cqr"] = cal.apply(q, levels)
            else:
                out.result["notes"].append(f"{ser.key}/{m}: too few matured labels to calibrate")
            for name, qv in variants.items():
                for j, t in enumerate(targets):
                    for k, lv in enumerate(levels):
                        out.rows.append(Forecast(tenant_id=tenant_id, run_id=run_id, series_id=ser.id,
                                                 model=name, target_date=t, quantile=lv,
                                                 lead=(t - origin).days, value=float(qv[j, k])))  # fmt: skip
        out.result["series"][ser.key] = per_series | {"last_observed": hist.last.isoformat(),
                                                      "backtest_seconds": round(time.perf_counter() - t0, 2)}  # fmt: skip
    for m, fm in pooled.items():
        if fm:
            rows, overall = _metric_rows(tenant_id, run_id, None, m, fm, levels)
            out.rows += rows
            out.result["models"][m] = overall | {"n": int(sum(len(f.y) for f in fm)),
                                                 "backtest_fit_seconds": round(bt_seconds.get(m.removesuffix("+cqr"), 0), 2),
                                                 "final_fit_seconds": round(timings.get(m.removesuffix("+cqr"), 0), 2)}  # fmt: skip
    out.result["worker_peak_memory_mb"] = peak_memory_mb()
    ranked = sorted(
        (v["wis"], m) for m, v in out.result["models"].items() if v.get("wis") is not None
    )
    out.result["selected_by_backtest_wis"] = ranked[0][1] if ranked else None
    return out


JOBS: dict[str, Callable[..., JobOutput]] = {
    "forecast": forecast_job,
    "backtest": partial(forecast_job, final_forecast=False),
    "training": challenger_job,
    "challenger": challenger_job,
    "monitor": monitor_job,
    "policy": policy_job,
    "experiment": experiment_job,
}

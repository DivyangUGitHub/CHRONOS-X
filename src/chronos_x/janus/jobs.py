"""Worker jobs for model versions: training, shadow comparison and monitoring.

Each job computes first and returns a `commit` callback. The worker runs that callback inside the
fenced finalize transaction, so a stale worker can neither register a version nor move the state.
"""

import secrets
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

import numpy as np
from sqlalchemy import delete, func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from chronos_x.chronos.interfaces import QUANTILES, CovariateBook, Forecaster, History
from chronos_x.chronos.registry import NEURAL, models
from chronos_x.chronos.selection.origins import backtest, history_as_of, rolling_origins
from chronos_x.chronos.statistical.naive import SeasonalNaive
from chronos_x.chronos.tabular.direct import DirectTrees
from chronos_x.chronos.uncertainty.calibrate import Calibration, fit_cqr
from chronos_x.core.clock import origin_instant
from chronos_x.core.config import load_config
from chronos_x.core.settings import get_settings
from chronos_x.db import repositories as repo
from chronos_x.db.models import (
    DriftEvent,
    MetricWindow,
    ModelAlias,
    ModelVersion,
    Run,
    Series,
    Snapshot,
    Tenant,
)
from chronos_x.ingestion.revisions import Revision
from chronos_x.janus import states
from chronos_x.janus.drift import (
    Adwin,
    PageHinkley,
    calibrate_page_hinkley,
    psi,
    psi_threshold,
)
from chronos_x.janus.promotion import compare
from chronos_x.janus.trace import Scored, daily_mean, stable_scale, trace
from chronos_x.mlops.artifacts import as_stored, digest, load_bundle, read_manifest, save_bundle
from chronos_x.observability import metrics

MAX_LEAD = 14  # seven-day horizon plus slack for late reports
RECENT_DAYS = 120
STRATEGIES = ("scheduled", "expanding", "recent", "replay")


@dataclass
class JobOutput:
    result: dict[str, Any]
    rows: list[Any] = field(default_factory=list)
    commit: Callable[[Session], None] | None = None


Progress = Callable[[str], None]


def artifact_path(key: str) -> Path:
    root = (get_settings().data_dir / "artifacts").resolve()
    path = (root / key).resolve()
    if not path.is_relative_to(root):
        raise ValueError("artifact key escapes the store")
    return path


def champion(s: Session, tenant_id: uuid.UUID) -> ModelVersion | None:
    alias = s.get(ModelAlias, (tenant_id, "champion"))
    return s.get(ModelVersion, alias.version_id) if alias else None


def calibrations(manifest: dict[str, Any]) -> dict[str, Calibration]:
    return {
        k: Calibration({(lo, hi): d for lo, hi, d in v["offsets"]}, v["n"])
        for k, v in manifest["provenance"]["calibration"].items()
    }


@dataclass
class Data:
    series: Series
    ledger: list[Revision]
    exog: CovariateBook | None


def _load(s: Session, tenant_id: uuid.UUID, cutoff: datetime, keys: set[str] | None = None) -> list[Data]:  # fmt: skip
    rows = s.scalars(select(Series).where(Series.tenant_id == tenant_id).order_by(Series.key))
    out = []
    for x in rows:
        led = repo.ledger(s, tenant_id, x.id, cutoff)
        if led and (keys is None or x.key in keys):
            out.append(Data(x, led, repo.covariate_book(s, tenant_id, x.id, cutoff)))
    return out


def fit_strategy(
    strategy: str, name: str, h: History, seed: int, budget: str, base: Forecaster | None
) -> Forecaster:
    """Refit on everything, refit on recent data, or fine-tune the current network with replay."""
    if strategy == "replay":
        if base is None or name not in NEURAL:
            raise ValueError("the replay strategy updates an existing neural champion")
        old = np.arange(55, max(56, len(base.h.values) - MAX_LEAD))  # type: ignore[attr-defined]
        rng = np.random.default_rng(seed)
        reservoir = np.sort(rng.choice(old, min(64, len(old)), replace=False))
        # The reservoir indexes the champion's own history; shift it onto the longer one.
        shift = (base.h.start - h.start).days  # type: ignore[attr-defined]
        base.update(h, reservoir + shift)  # type: ignore[attr-defined]
        return base
    m = models(budget)[name](seed)
    m.fit(h.recent(RECENT_DAYS) if strategy == "recent" else h, MAX_LEAD)
    return m


def challenger_job(
    s: Session, run_id: uuid.UUID, tenant_id: uuid.UUID, params: dict[str, Any], progress: Progress,
    check_cancel: Callable[[], None],
) -> JobOutput:  # fmt: skip
    """Train a candidate on data that ends before the shadow window, then score it against the
    champion (or the seasonal naive when there is none) on identical later evenings."""
    snap = s.get(Snapshot, uuid.UUID(params["snapshot_id"]))
    tenant = s.get(Tenant, tenant_id)
    run = s.get(Run, run_id)
    if snap is None or tenant is None or run is None:
        raise ValueError("snapshot not found")
    rules = load_config("promotion")
    name, strategy, seed = params["model"], params["strategy"], int(params["seed"])
    end = snap.cutoff.date()
    through = end - timedelta(rules["shadow_days"]) if params["shadow"] else end
    train_cutoff = origin_instant(through)
    data = _load(s, tenant_id, snap.cutoff)
    incumbent = champion(s, tenant_id)
    old_bundle: dict[str, Forecaster] = {}
    old_cal: dict[str, Calibration] = {}
    if incumbent:
        path = artifact_path(incumbent.artifact_key)
        old_bundle = load_bundle(path, incumbent.artifact_digest)
        old_cal = calibrations(read_manifest(path))

    fitted: dict[str, Forecaster] = {}
    offsets: dict[str, Any] = {}
    cal: dict[str, Calibration | None] = {}
    t0 = time.perf_counter()
    for d in data:
        check_cancel()
        key = d.series.key
        h = history_as_of(d.ledger, train_cutoff, d.exog)
        progress(f"{key}: {strategy} training of {name} on {len(h.values)} days through {h.last}")
        factory = models(params["budget"])[name]
        folds, fails = backtest(d.ledger, train_cutoff, rolling_origins(through, 7, 4), 7,
                                {name: lambda f=factory: f(seed)}, QUANTILES, exog=d.exog)  # type: ignore[misc]  # fmt: skip
        if fails:
            raise ValueError(f"{key}: {fails[0]}")
        c = fit_cqr(np.concatenate([f.y for f in folds]), np.vstack([f.q for f in folds]),
                    QUANTILES) if folds else None  # fmt: skip
        cal[key] = c
        if c:
            offsets[key] = {"n": c.n, "offsets": [[lo, hi, v] for (lo, hi), v in c.offsets.items()]}
        fitted[key] = fit_strategy(strategy, name, h, seed, params["budget"], old_bundle.get(key))
    seconds = time.perf_counter() - t0

    artifact_key = f"{tenant_id}/{secrets.token_hex(16)}"
    provenance = {
        "tenant": tenant.slug, "model": name, "strategy": strategy, "seed": seed,
        "snapshot_id": str(snap.id), "snapshot_digest": snap.digest, "run_id": str(run_id),
        "trained_through": through.isoformat(), "calibration": offsets,
        "parent": str(incumbent.id) if incumbent else None, "source": source_digest(),
    }  # fmt: skip
    artifact_digest = save_bundle(artifact_path(artifact_key), fitted, provenance)

    evidence: dict[str, Any] | None = None
    if params["shadow"]:
        days = [through + timedelta(i) for i in range((end - through).days)]
        ours: list[Scored] = []
        inputs: list[dict[str, float]] = []
        theirs: list[Scored] = []
        # Score what would be deployed: the reloaded artifact, not the in-memory object.
        reloaded = load_bundle(artifact_path(artifact_key), artifact_digest)
        for d in data:
            check_cancel()
            key = d.series.key
            h = history_as_of(d.ledger, train_cutoff, d.exog)
            scale = stable_scale(h.labels())
            base = old_bundle.get(key)
            if base is None or strategy == "replay":
                base = load_bundle(artifact_path(incumbent.artifact_key))[key] if incumbent else SeasonalNaive()  # fmt: skip
                if not incumbent:
                    base.fit(h, MAX_LEAD)
            theirs += trace(key, base, d.ledger, d.exog, days, snap.cutoff, scale,
                            calibration=old_cal.get(key))  # fmt: skip
            ours += trace(key, reloaded[key], d.ledger, d.exog, days, snap.cutoff, scale,
                          calibration=cal[key])  # fmt: skip
            tree = reloaded[key]
            if isinstance(tree, DirectTrees):
                seen = history_as_of(d.ledger, snap.cutoff, d.exog)
                if effect := tree.importance(seen, seen.index(through)):
                    inputs.append(effect)
        evidence = compare(theirs, ours, rules, seconds) | {
            "incumbent": f"v{incumbent.number} {incumbent.model}" if incumbent else "seasonal naive (no champion yet)",
        }  # fmt: skip
        if inputs:
            evidence["inputs"] = {k: round(float(np.mean([i[k] for i in inputs])), 4) for k in inputs[0]}  # fmt: skip
        evidence = as_stored(evidence)
        progress(f"shadow decision {evidence['decision']}: {evidence['reasons'][0]}")

    from chronos_x.mlops.tracking import log_training

    metrics = {"fit_seconds": seconds}
    if evidence and "metric" in evidence:
        metrics |= {"shadow_wis_challenger": evidence["metric"]["challenger"],
                    "shadow_wis_champion": evidence["metric"]["champion"],
                    "shadow_coverage_80": evidence["coverage_80"]["challenger"]}  # fmt: skip
    mlflow_id = log_training(tenant.slug, f"{name}-{strategy}",
                             {k: provenance[k] for k in ("model", "strategy", "seed", "trained_through", "snapshot_digest")},
                             metrics, {"artifact_digest": artifact_digest, "run_id": str(run_id)},
                             read_manifest(artifact_path(artifact_key)))  # fmt: skip
    version_id, actor = uuid.uuid4(), run.created_by

    def commit(tx: Session) -> None:
        number = (tx.scalar(select(func.max(ModelVersion.number)).where(ModelVersion.tenant_id == tenant_id)) or 0) + 1  # fmt: skip
        decision = evidence["decision"] if evidence else None
        tx.add(ModelVersion(
            id=version_id, tenant_id=tenant_id, number=number, model=name, strategy=strategy,
            state={"REVIEW": "SHADOW", "HOLD": "SHADOW", "REJECT": "REJECTED"}.get(decision or "", "CANDIDATE"),
            artifact_key=artifact_key, artifact_digest=artifact_digest, snapshot_id=snap.id,
            run_id=run_id, trained_through=through, evidence=evidence,
            evidence_digest=digest(evidence) if evidence else None, mlflow_run_id=mlflow_id,
            created_by=actor))  # fmt: skip
        tx.flush()
        if evidence and states.current(tx, tenant_id).state == "TRAINING":
            reason = f"v{number} {name}: {evidence['reasons'][0]}"
            states.move(tx, tenant_id, "SHADOW", f"v{number} trained; shadow scored", states.SYSTEM)
            states.move(tx, tenant_id, "REVIEW" if decision == "REVIEW" else "WATCH", reason, states.SYSTEM)  # fmt: skip

    return JobOutput(
        {"version_id": str(version_id), "model": name, "strategy": strategy, "evidence": evidence,
         "artifact_digest": artifact_digest, "trained_through": through.isoformat(),
         "fit_seconds": round(seconds, 2), "mlflow": mlflow_id is not None},
        commit=commit,
    )  # fmt: skip


def source_digest() -> str:
    """Digest of the package source, so a manifest names the code that produced it."""
    import hashlib

    root = Path(__file__).resolve().parents[1]
    h = hashlib.sha256()
    for f in sorted(root.rglob("*.py")):
        h.update(f.relative_to(root).as_posix().encode() + f.read_bytes().replace(b"\r\n", b"\n"))
    return h.hexdigest()


def analyse(rows: list[Scored], cfg: dict[str, Any], reference_days: int) -> dict[str, Any]:
    """Residual detectors on the pooled daily loss. The first `reference_days` matured days calibrate
    the threshold and are never tested."""
    daily = daily_mean(rows)
    ref = np.array([v for _, v in daily[:reference_days]])
    test = daily[reference_days:]
    out: dict[str, Any] = {
        "daily": [[d.isoformat(), round(v, 4)] for d, v in daily], "reference_days": len(ref),
        "tested_days": len(test), "alarms": [], "statistic": [], "threshold": None, "degraded_on": None,
    }  # fmt: skip
    if len(ref) < reference_days or len(test) == 0:
        return out | {"status": f"collecting reference losses ({len(ref)} of {reference_days})"}
    ph_cfg = cfg["page_hinkley"]
    horizon = max(len(test), 28)
    limit = calibrate_page_hinkley(ref, ph_cfg["delta"], ph_cfg["false_alarm"], horizon)
    ph, adwin = PageHinkley(limit, ph_cfg["delta"]), Adwin(cfg["adwin_delta"])
    for v in ref:  # warm start of the running means; alarms cannot fire on the reference
        ph.update(float(v))
        adwin.update(float(v))
    ph.total = ph.low = 0.0
    streak = 0
    for i, (d, v) in enumerate(test):
        fired, cut = ph.update(v), adwin.update(v)
        out["statistic"].append([d.isoformat(), round(ph.statistic, 4)])
        if i + 1 < cfg["sample_floor"]:
            continue
        streak = streak + 1 if fired else 0
        if fired and not any(a["detector"] == "page_hinkley" for a in out["alarms"]):
            out["alarms"].append({"detector": "page_hinkley", "period": d.isoformat(),
                                  "statistic": round(ph.statistic, 4), "threshold": round(limit, 4)})  # fmt: skip
        if cut and not any(a["detector"] == "adwin" for a in out["alarms"]):
            out["alarms"].append({"detector": "adwin", "period": d.isoformat(),
                                  "statistic": round(v, 4), "threshold": cfg["adwin_delta"]})  # fmt: skip
        if streak >= cfg["persistence_days"] and out["degraded_on"] is None:
            out["degraded_on"] = d.isoformat()
    return out | {"threshold": round(limit, 4), "status": "monitoring"}


def monitor_job(
    s: Session, run_id: uuid.UUID, tenant_id: uuid.UUID, params: dict[str, Any], progress: Progress,
    check_cancel: Callable[[], None],
) -> JobOutput:  # fmt: skip
    tenant = s.get(Tenant, tenant_id)
    version = champion(s, tenant_id)
    if tenant is None or tenant.sim_date is None or version is None:
        raise ValueError("no champion to monitor; approve a model first")
    cfg = load_config("drift")
    path = artifact_path(version.artifact_key)
    bundle = load_bundle(path, version.artifact_digest)
    cal = calibrations(read_manifest(path))
    cutoff, today = repo.workspace_cutoff(tenant), tenant.sim_date
    origins = [version.trained_through + timedelta(i)
               for i in range((today - version.trained_through).days)]  # fmt: skip
    if not origins:
        raise ValueError("the champion has no days after its training window yet")
    rows: list[Scored] = []
    events: list[dict[str, Any]] = []
    inputs = []
    for d in _load(s, tenant_id, cutoff, set(bundle)):
        check_cancel()
        key = d.series.key
        progress(f"{key}: replaying {len(origins)} evenings for v{version.number}")
        train = history_as_of(d.ledger, origin_instant(version.trained_through), d.exog)
        rows += trace(key, bundle[key], d.ledger, d.exog, origins, cutoff, stable_scale(train.labels()),
                      leads=(1, 7), calibration=cal.get(key))  # fmt: skip
        now = history_as_of(d.ledger, cutoff)
        ref = train.values[-cfg["reference_days"] :]
        cur = now.values[-cfg["current_days"] :]
        ref, cur = ref[np.isfinite(ref)], cur[np.isfinite(cur)]
        if min(len(ref), len(cur)) >= cfg["sample_floor"]:
            from scipy.stats import wasserstein_distance

            value, limit = psi(ref, cur), psi_threshold(ref, len(cur), cfg["psi_threshold"])
            inputs.append({"series": key, "psi": round(value, 3), "threshold": round(limit, 3),
                           "wasserstein": round(float(wasserstein_distance(ref, cur)) / (float(ref.std()) or 1.0), 3),
                           "missing_share": round(float(np.isnan(now.values[-cfg["current_days"]:]).mean()), 3)})  # fmt: skip
            if value > limit:
                events.append({"series_id": d.series.id, "detector": "psi", "kind": "input", "period": today,
                               "statistic": value, "threshold": limit})  # fmt: skip
    one = [r for r in rows if r.lead == 1]
    found = analyse(one, cfg, cfg["reference_days"])
    for a in found["alarms"]:
        events.append({"series_id": None, "detector": a["detector"], "kind": "residual",
                       "period": date.fromisoformat(a["period"]), "statistic": a["statistic"],
                       "threshold": a["threshold"]})  # fmt: skip
    since = today - timedelta(cfg["current_days"])
    last = [r for r in one if r.target > since]
    scored = [r for r in last if r.status == "ok"]
    # Yesterday's report arrives this morning; anything older that is absent counts as missing.
    missing = [r for r in last if r.status == "missing" and r.target < today]
    due = [r for r in last if r.target < today]
    missing_share = len(missing) / len(due) if due else 0.0
    cover = float(np.mean([r.covered_80 for r in scored])) if len(scored) >= cfg["sample_floor"] else None  # type: ignore[arg-type]  # fmt: skip
    if cover is not None and cover < cfg["coverage_floor"]:
        events.append({"series_id": None, "detector": "coverage_80", "kind": "calibration", "period": today,
                       "statistic": cover, "threshold": cfg["coverage_floor"]})  # fmt: skip
    paused = missing_share > cfg["missing_share_pause"]
    if paused:
        events.append({"series_id": None, "detector": "missing_labels", "kind": "quality", "period": today,
                       "statistic": missing_share, "threshold": cfg["missing_share_pause"]})  # fmt: skip
    result = found | {
        "version_id": str(version.id), "version": version.number, "model": version.model,
        "trained_through": version.trained_through.isoformat(), "monitored_through": today.isoformat(),
        "coverage_80": cover, "missing_share": round(missing_share, 3), "inputs": inputs,
        "by_lead": {str(k): _lead(rows, k) for k in (1, 7)},
        "restated_changes": sum(r.status == "ok" and r.y != r.restated for r in one),
        "events": [e | {"series_id": str(e["series_id"]) if e["series_id"] else None,
                        "period": e["period"].isoformat()} for e in events],
    }  # fmt: skip
    ids = {x.key: x.id for x in s.scalars(select(Series).where(Series.tenant_id == tenant_id))}
    windows = _windows(one, ids, tenant_id, version.id)

    def commit(tx: Session) -> None:
        for e in events:
            tx.execute(insert(DriftEvent).values(tenant_id=tenant_id, version_id=version.id, detail={}, **e)
                       .on_conflict_do_nothing())  # fmt: skip
        tx.execute(delete(MetricWindow).where(MetricWindow.tenant_id == tenant_id,
                                              MetricWindow.version_id == version.id))  # fmt: skip
        tx.add_all(windows)
        reconcile(tx, tenant_id, run_id)
        row = states.current(tx, tenant_id, lock=True)
        row.monitored_through = today
        _advance(tx, tenant_id, result, paused)
        for e in events:
            metrics.DRIFT.labels(e["detector"]).inc()

    return JobOutput(result, commit=commit)


def _lead(rows: list[Scored], lead: int) -> dict[str, Any]:
    ok = [r for r in rows if r.lead == lead and r.status == "ok"]
    return {
        "n": len(ok),
        "scaled_error": round(float(np.mean([r.scaled_error for r in ok])), 4) if ok else None,  # type: ignore[arg-type]
        "coverage_80": round(float(np.mean([r.covered_80 for r in ok])), 3) if ok else None,  # type: ignore[arg-type]
    }


def _windows(
    rows: list[Scored], ids: dict[str, uuid.UUID], tenant_id: uuid.UUID, version_id: uuid.UUID
) -> list[MetricWindow]:
    groups: dict[tuple[str, date], list[Scored]] = {}
    for r in rows:
        groups.setdefault((r.series, r.target + timedelta(6 - r.target.weekday())), []).append(r)
    out = []
    for (key, week), rs in groups.items():
        ok = [r for r in rs if r.status == "ok"]
        mean = lambda xs: float(np.mean(xs)) if xs else None  # noqa: E731
        out.append(MetricWindow(tenant_id=tenant_id, version_id=version_id, series_id=ids[key], week_ending=week,
                                n=len(ok), mae=mean([abs(r.y - r.median) for r in ok]),  # type: ignore[operator]
                                mase=mean([r.scaled_error for r in ok]), coverage_80=mean([r.covered_80 for r in ok]),
                                missing=sum(r.status == "missing" for r in rs)))  # fmt: skip
    return out


def reconcile(s: Session, tenant_id: uuid.UUID, ignore: uuid.UUID | None = None) -> None:
    """TRAINING without an active challenger job means that job failed or was cancelled."""
    if states.current(s, tenant_id).state != "TRAINING":
        return
    active = s.scalar(select(func.count()).select_from(Run).where(
        Run.tenant_id == tenant_id, Run.kind == "challenger", Run.id != (ignore or uuid.UUID(int=0)),
        Run.state.in_(["QUEUED", "RUNNING", "INTERRUPTED"])))  # fmt: skip
    if not active:
        states.move(s, tenant_id, "DEGRADED", "challenger job ended without a result", states.SYSTEM)  # fmt: skip


def _advance(s: Session, tenant_id: uuid.UUID, result: dict[str, Any], paused: bool) -> None:
    state = states.current(s, tenant_id).state
    if state in ("PAUSED", "TRAINING", "SHADOW", "REVIEW"):
        return
    if paused:
        states.move(s, tenant_id, "PAUSED", f"quality gate: {result['missing_share']:.0%} of recent labels are missing",
                    states.SYSTEM)  # fmt: skip
        return
    residual = [a["detector"] for a in result["alarms"]]
    other = [e["detector"] for e in result["events"] if e["kind"] in ("input", "calibration")]
    target = "DEGRADED" if result["degraded_on"] else "WATCH" if residual or other else "HEALTHY"
    if target == state:
        return
    reason = {
        "DEGRADED": f"loss increase persisted through {result['degraded_on']} ({', '.join(residual)})",
        "WATCH": f"signals without persistent loss increase: {', '.join(residual + other)}",
        "HEALTHY": "no active signals",
    }[target]
    if state in ("PROMOTED", "ROLLED_BACK", "HEALTHY") and target == "DEGRADED":
        states.move(s, tenant_id, "WATCH", f"signals: {', '.join(residual)}", states.SYSTEM)
    elif state == "DEGRADED" and target == "HEALTHY":
        states.move(s, tenant_id, "WATCH", reason, states.SYSTEM)
    states.move(s, tenant_id, target, reason, states.SYSTEM)

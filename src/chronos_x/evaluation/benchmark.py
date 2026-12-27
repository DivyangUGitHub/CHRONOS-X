"""Benchmark on SYNTHETIC data under configs/protocol.yaml.

Order of evidence: validation origins choose the model and the ensemble weights, later calibration
origins fit the interval offsets, and the final period is scored once with both frozen. Each phase's
labels end before the next phase's first origin.
"""

import hashlib
import json
import os
import platform
import time
from collections.abc import Iterable
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Any

import numpy as np

from chronos_x.chronos.interfaces import QUANTILES, CovariateBook, Forecaster
from chronos_x.chronos.registry import models as registry
from chronos_x.chronos.selection.ensemble import Combiner, fit_combiner
from chronos_x.chronos.selection.origins import history_as_of
from chronos_x.chronos.uncertainty.calibrate import fit_cqr
from chronos_x.core.clock import origin_instant
from chronos_x.core.config import load_config
from chronos_x.core.settings import ROOT, get_settings
from chronos_x.evaluation.metrics import evaluate, seasonal_scale, weighted_interval_score
from chronos_x.fixtures.generate import SeriesData, generate, local_tenants
from chronos_x.ingestion.revisions import Revision, latest_as_of
from chronos_x.janus.promotion import block_bootstrap

SLACK = 8  # days between the origin and the last visible report, on top of the horizon
MID = QUANTILES.index(0.5)


@dataclass(frozen=True)
class Study:
    """One series with everything a worker process needs."""

    tenant: str
    key: str
    region: str
    ledger: list[Revision]
    exog: CovariateBook
    truth: dict[date, int]
    start: date
    days: int
    seed: int
    neural: bool

    @property
    def cutoff(self) -> datetime:
        return origin_instant(self.start + timedelta(self.days + 9))


def protocol(profile: dict[str, Any]) -> tuple[dict[str, Any], str]:
    merged = load_config("protocol") | profile.get("protocol", {})
    return merged, hashlib.sha256(json.dumps(merged, sort_keys=True).encode()).hexdigest()


def _ts(x: str) -> datetime:
    return datetime.fromisoformat(x.replace("Z", "+00:00"))


def ledger_of(data: SeriesData) -> tuple[list[Revision], CovariateBook]:
    led = [Revision(data.key, date.fromisoformat(e["period"]), int(e["revision"]), float(e["target"]),
                    _ts(e["available_at"]), e["censored"] == "true") for e in data.events]  # fmt: skip
    book = CovariateBook.from_rows((c["name"], date.fromisoformat(c["target_date"]), float(c["value"]),
                                    _ts(c["issued_at"])) for c in data.covariates)  # fmt: skip
    return led, book


def studies(cfg: dict[str, Any], proto: dict[str, Any]) -> list[Study]:
    tenants = local_tenants(cfg["days"], cfg.get("hotels", 12))
    data = generate(cfg["seed"], cfg["days"], cfg["start"], tenants)
    return [Study(slug, d.key, d.region, *ledger_of(d), dict(d.truth), cfg["start"], cfg["days"], cfg["seed"],
                  i < proto["neural"]["series_per_tenant"])
            for slug, rows in data.items() for i, d in enumerate(rows)]  # fmt: skip


def phases(start: date, days: int, horizon: int, p: dict[str, Any]) -> dict[str, list[date]]:
    """Origins of each phase. `holdout[0]` is the evening before the final period starts."""
    first = start + timedelta(days - p["final_evaluation_days"])
    end = start + timedelta(days - 1)
    cal_last = first - timedelta(horizon + 1)
    cal = [cal_last - timedelta(p["calibration"]["step_days"] * i) for i in range(p["calibration"]["origins"])][::-1]  # fmt: skip
    val_last = cal[0] - timedelta(horizon)
    val = [val_last - timedelta(p["validation"]["step_days"] * i) for i in range(p["validation"]["origins"])][::-1]  # fmt: skip
    hold = []
    o = first - timedelta(1)
    while o + timedelta(horizon) <= end:
        hold.append(o)
        o += timedelta(p["holdout_step_days"])
    return {"validation": val, "calibration": cal, "holdout": hold}


Rows = dict[str, Any]


def _score(st: Study, model: Forecaster, origins: Iterable[date], horizon: int, scale: float,
           actual: dict[date, tuple[float, bool]], tag: Rows) -> list[Rows]:  # fmt: skip
    out = []
    for o in origins:
        targets = [o + timedelta(h) for h in range(1, horizon + 1)]
        keep = [t for t in targets if t in actual and not actual[t][1]]
        model.rebase(history_as_of(st.ledger, origin_instant(o), st.exog))
        q = model.predict(targets, QUANTILES)
        out.append(tag | {"origin": o, "targets": keep, "y": np.array([actual[t][0] for t in keep]),
                          "q": q[[(t - o).days - 1 for t in keep]], "all_q": q, "scale": scale,
                          "excluded": horizon - len(keep)})  # fmt: skip
    return out


def run_series(st: Study, p: dict[str, Any]) -> tuple[list[Rows], dict[str, float], list[str]]:
    """Every model on one series: one frozen fit per phase, plus scheduled refits in the final period."""
    final = latest_as_of(st.ledger, st.cutoff)
    actual = {d: (r.value, r.censored) for (_, d), r in final.items() if r.value is not None}
    reg = registry("local")
    rows: list[Rows] = []
    seconds: dict[str, float] = {}
    failures: list[str] = []
    for horizon in p["horizons"]:
        ph = phases(st.start, st.days, horizon, p)
        names = list(p["models"])
        if st.neural and horizon == p["neural"]["horizon"]:
            names += p["neural"]["models"]
        for name in names:
            t0 = time.perf_counter()
            try:
                for phase, origins in ph.items():
                    hist = history_as_of(st.ledger, origin_instant(origins[0]), st.exog)
                    model = reg[name](st.seed)
                    model.fit(hist, horizon + SLACK)
                    scale = seasonal_scale(hist.labels()) or 1.0
                    tag = {"tenant": st.tenant, "series": st.key, "horizon": horizon, "model": name, "phase": phase}  # fmt: skip
                    rows += _score(st, model, origins, horizon, scale, actual, tag | {"track": "fixed"})  # fmt: skip
                    if phase != "holdout" or horizon not in p["adaptive_horizons"]:
                        continue
                    every = p["adaptive_refit_days"] // p["holdout_step_days"]
                    for i in range(0, len(origins), every):
                        if i:
                            model = reg[name](st.seed)
                            model.fit(history_as_of(st.ledger, origin_instant(origins[i]), st.exog), horizon + SLACK)  # fmt: skip
                        rows += _score(st, model, origins[i : i + every], horizon, scale, actual, tag | {"track": "adaptive"})  # fmt: skip
            except ValueError as e:
                failures.append(f"{st.key} {name} h{horizon}: {e}")
                rows = [r for r in rows if (r["series"], r["model"], r["horizon"]) != (st.key, name, horizon)]  # fmt: skip
            seconds[name] = seconds.get(name, 0.0) + time.perf_counter() - t0
    rows += _blend(rows, p)
    return rows, seconds, failures


def _blend(rows: list[Rows], p: dict[str, Any]) -> list[Rows]:
    out = []
    for horizon in p["horizons"]:
        have = [r for r in rows if r["horizon"] == horizon and r["model"] in p["models"]]
        members = tuple(m for m in p["models"] if any(r["model"] == m for r in have))
        if len(members) < 2:
            continue
        at = {(r["phase"], r["track"], r["origin"], r["model"]): r for r in have}
        val = sorted({r["origin"] for r in have if r["phase"] == "validation"})
        ref = [at["validation", "fixed", o, members[0]] for o in val]
        q = np.stack([np.vstack([at["validation", "fixed", o, m]["q"] for o in val]) for m in members])  # fmt: skip
        leads = np.concatenate([[(t - r["origin"]).days for t in r["targets"]] for r in ref])
        c: Combiner = fit_combiner(members, np.concatenate([r["y"] for r in ref]), q, leads, QUANTILES)  # fmt: skip
        for (phase, track, o, m), r in at.items():
            if m == members[0]:
                got = [at[phase, track, o, x] for x in members]
                n = list(range(1, horizon + 1))
                full = c.apply(p["ensemble"], np.stack([g["all_q"] for g in got]), n)
                pick = [(t - o).days - 1 for t in r["targets"]]
                out.append(r | {"model": p["ensemble"], "all_q": full, "q": full[pick]})
    return out


def calibrated(rows: list[Rows]) -> list[Rows]:
    """Interval offsets per series, model and horizon, fitted on the calibration phase only."""
    out = []
    cal: dict[tuple[str, str, int], list[Rows]] = {}
    for r in rows:
        if r["phase"] == "calibration":
            cal.setdefault((r["series"], r["model"], r["horizon"]), []).append(r)
    fits = {k: fit_cqr(np.concatenate([r["y"] for r in v]), np.vstack([r["q"] for r in v]), QUANTILES)
            for k, v in cal.items()}  # fmt: skip
    for r in rows:
        fit = fits.get((r["series"], r["model"], r["horizon"]))
        if r["phase"] == "holdout" and fit:
            out.append(r | {"model": r["model"] + "+cqr", "q": fit.apply(r["q"], QUANTILES),
                            "all_q": fit.apply(r["all_q"], QUANTILES)})  # fmt: skip
    return out


def scaled(r: Rows) -> float:
    return weighted_interval_score(r["y"], r["q"], QUANTILES) / r["scale"]


def summarise(rows: list[Rows], p: dict[str, Any]) -> list[dict[str, Any]]:
    """One line per horizon, track and model on origins where every compared model has a forecast."""
    out = []
    neural = set(p["neural"]["models"])
    for horizon in p["horizons"]:
        for track in ("fixed", "adaptive"):
            cell = [r for r in rows if r["phase"] == "holdout" and r["horizon"] == horizon and r["track"] == track and len(r["y"])]  # fmt: skip
            if not cell:
                continue
            base = {(r["series"], r["origin"]): scaled(r) for r in cell if r["model"] == "seasonal_naive"}  # fmt: skip
            for m in dict.fromkeys(r["model"] for r in cell):
                rs = [r for r in cell if r["model"] == m]
                y, q = np.concatenate([r["y"] for r in rs]), np.vstack([r["q"] for r in rs])
                sc = np.concatenate([np.full(len(r["y"]), r["scale"]) for r in rs])
                line = {k: None if v is None else round(v, 4) for k, v in evaluate(y, q, QUANTILES, sc).items()}  # fmt: skip
                per = {s: float(np.mean([scaled(r) for r in rs if r["series"] == s])) for s in sorted({r["series"] for r in rs})}  # fmt: skip
                volume = {s: float(np.sum([r["y"].sum() for r in rs if r["series"] == s])) for s in per}  # fmt: skip
                worst = max(per, key=lambda s: per[s])
                origins = sorted({r["origin"] for r in rs})
                diff = np.array([np.mean([scaled(r) - base[r["series"], o] for r in rs if r["origin"] == o]) for o in origins])  # fmt: skip
                block = max(1, -(-horizon // p["holdout_step_days"]))
                lo, hi = block_bootstrap(diff, block, p["bootstrap_samples"])
                ref = float(np.mean([base[r["series"], r["origin"]] for r in rs]))
                leads = np.concatenate([[(t - r["origin"]).days for t in r["targets"]] for r in rs])
                err = np.abs(y - q[:, MID]) / sc
                enough = len(origins) // block >= p["min_independent_blocks"]
                out.append({"horizon": horizon, "track": track, "model": m, "series": len(per), "origins": len(origins),
                            "rows": len(y), "excluded": sum(r["excluded"] for r in rs),
                            "scaled_wis_macro": round(float(np.mean(list(per.values()))), 4),
                            "scaled_wis_volume": round(float(np.average(list(per.values()), weights=list(volume.values()))), 4),
                            "versus_baseline": {"relative": round(float(diff.mean()) / ref, 4), "low": round(lo / ref, 4),
                                                "high": round(hi / ref, 4), "blocks": len(origins) // block,
                                                "evidence": "sufficient" if enough else "insufficient"},
                            "worst_series": [worst, round(per[worst], 4)],
                            "mase_by_lead": {str(k): round(float(err[leads == k].mean()), 3) for k in (1, 7, 14, 30, 60, 90) if (leads == k).any()},
                            "subset": m.removesuffix("+cqr") in neural, **line})  # fmt: skip
    return out


def select(rows: list[Rows], p: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for h in p["horizons"]:
        score = {}
        for m in [*p["models"], p["ensemble"]]:
            v = [scaled(r) for r in rows if r["phase"] == "validation" and r["horizon"] == h and r["model"] == m and len(r["y"])]  # fmt: skip
            if v:
                score[m] = round(float(np.mean(v)), 4)
        out[str(h)] = {"chosen": min(score, key=lambda m: score[m]), "validation": score}
    return out


def decisions(tenant: str, sts: list[Study], rows: list[Rows], models: list[str], p: dict[str, Any]) -> dict[str, Any]:  # fmt: skip
    """Forecast models crossed with preparation policies on identical final-period days."""
    from chronos_x.chronos.uncertainty.scenarios import dependence_blocks, sample_paths
    from chronos_x.oracle.policies import Case, compare

    d = p["decisions"]
    at = {(r["origin"], r["model"], r["series"]): r["all_q"] for r in rows
          if r["phase"] == "holdout" and r["track"] == "fixed" and r["horizon"] == 7}  # fmt: skip
    cases = []
    for o in sorted({k[0] for k in at}):
        hist = [history_as_of(s.ledger, origin_instant(o)) for s in sts]
        blocks = dependence_blocks(hist, 7)
        q = {m: np.stack([at[o, m, s.key] for s in sts]) for m in models}
        paths = {m: sample_paths(v, QUANTILES, blocks, 100, sts[0].seed) for m, v in q.items()}
        for lead in d["leads"]:
            t = o + timedelta(lead)
            fixed = [1.1 * float(np.nanmean(h.values[h.index(t) % 7 :: 7][-8:])) for h in hist]
            cases.append(Case(np.array([s.truth[t] for s in sts]), np.array(fixed),
                              np.array([at[o, "seasonal_naive", s.key][lead - 1, MID] for s in sts]),
                              {m: v[:, lead - 1] for m, v in q.items()},
                              {m: v[:, :, lead - 1] for m, v in paths.items()}))  # fmt: skip
    capacity = int(d["capacity_share"] * np.mean([c.fixed.sum() for c in cases]))
    table = compare(cases, QUANTILES, d["shortage"], d["excess"], capacity)
    ref = np.array(next(r["daily_loss"] for r in table if r["policy"] == "fixed_rule"))
    for r in table:
        loss = np.array(r.pop("daily_loss"))
        lo, hi = block_bootstrap(loss - ref, 2 * len(d["leads"]), p["bootstrap_samples"])
        r["vs_fixed_rule"] = {"mean": round(float((loss - ref).mean()), 1), "low": round(lo, 1), "high": round(hi, 1)}  # fmt: skip
    table.sort(key=lambda r: r["mean_loss"])  # type: ignore[arg-type,return-value]
    return {"tenant": tenant, "days": len(cases), "sites": len(sts), "capacity": capacity, "table": table}  # fmt: skip


def environment() -> dict[str, Any]:
    from importlib.metadata import version

    from chronos_x.janus.jobs import source_digest

    return {"python": platform.python_version(), "machine": platform.machine(), "cpus": os.cpu_count(),
            "source": source_digest(),
            "packages": {p: version(p) for p in ("numpy", "scikit-learn", "lightgbm", "xgboost", "statsmodels", "torch", "ortools")}}  # fmt: skip


def prepare(profile: str, digest: str, study: str) -> int:
    """Log this look at the final period and cap threads. Returns the number of earlier looks."""
    log = ROOT / "docs" / "benchmarks" / "holdout_log.jsonl"
    log.parent.mkdir(parents=True, exist_ok=True)
    looks = [json.loads(x) for x in log.read_text().splitlines()] if log.is_file() else []
    with log.open("a", encoding="utf-8", newline="\n") as f:
        f.write(json.dumps({"at": datetime.now(UTC).isoformat(timespec="seconds"), "study": study,
                            "profile": profile, "protocol": digest}) + "\n")  # fmt: skip
    os.environ |= {
        "CHRONOS_WORKER_THREADS": "1",
        "OMP_NUM_THREADS": "1",
        "OPENBLAS_NUM_THREADS": "1",
    }
    get_settings.cache_clear()
    return sum(x["protocol"] == digest and x["study"] == study for x in looks)


def run(profile: str) -> dict[str, Any]:
    cfg = load_config(profile)
    p, digest = protocol(cfg)
    earlier = prepare(profile, digest, "benchmark")
    env, sts, t0 = environment(), studies(cfg, p), time.perf_counter()
    rows: list[Rows] = []
    seconds: dict[str, float] = {}
    failures: list[str] = []
    with ProcessPoolExecutor(cfg["processes"]) as pool:
        for i, (r, s, f) in enumerate(pool.map(run_series, sts, [p] * len(sts))):
            rows += r
            failures += f
            seconds = {k: seconds.get(k, 0) + s.get(k, 0) for k in {**seconds, **s}}
            print(f"[{i + 1}/{len(sts)}] {sts[i].key} after {time.perf_counter() - t0:.0f} s", flush=True)  # fmt: skip
        rows += calibrated(rows)
        chosen = select(rows, p)
        pick = list(dict.fromkeys(["seasonal_naive", chosen[str(p["horizons"][0])]["chosen"] + "+cqr"]))  # fmt: skip
        by_tenant: dict[str, list[Study]] = {}
        for st in sts:
            by_tenant.setdefault(st.tenant, []).append(st)
        jobs = [pool.submit(decisions, k, v, [r for r in rows if r["tenant"] == k], pick, p) for k, v in by_tenant.items()]  # fmt: skip
        policy = [j.result() for j in jobs]
    out = {"label": "SYNTHETIC data; losses are simulated", "profile": profile, "protocol": p,
           "protocol_digest": digest, "earlier_looks": earlier,
           "data": {"seed": cfg["seed"], "days": cfg["days"], "start": str(cfg["start"]), "series": len(sts)},
           "selection": chosen, "holdout": summarise(rows, p), "decisions": policy, "failures": failures,
           "fit_and_score_seconds": {k: round(v, 1) for k, v in sorted(seconds.items())},
           "wall_seconds": round(time.perf_counter() - t0, 1), "environment": env}  # fmt: skip
    _save(profile, "benchmark", out, rows)
    return out


def _save(profile: str, kind: str, out: dict[str, Any], rows: list[Rows]) -> None:
    import polars as pl

    folder = get_settings().data_dir / "benchmarks" / f"{profile}-{kind}"
    folder.mkdir(parents=True, exist_ok=True)
    flat = {
        k: [] for k in ("series", "horizon", "track", "phase", "model", "origin", "target", "y")
    }  # type: ignore[var-annotated]
    for r in rows:
        for t, y in zip(r["targets"], r["y"], strict=True):
            for k in ("series", "horizon", "track", "phase", "model", "origin"):
                flat[k].append(r[k])
            flat["target"].append(t)
            flat["y"].append(y)
    if rows:
        q = np.vstack([r["q"] for r in rows])
        cols = {f"q{int(100 * lv):02d}": q[:, i] for i, lv in enumerate(QUANTILES)}
        pl.DataFrame({**flat, **cols}).write_parquet(folder / "forecasts.parquet")
    path = ROOT / "docs" / "benchmarks" / f"{profile}-{kind}.json"
    path.write_text(json.dumps(out, indent=1, default=str) + "\n", encoding="utf-8", newline="\n")
    print(f"summary: {path.relative_to(ROOT)}; raw rows: {folder}")

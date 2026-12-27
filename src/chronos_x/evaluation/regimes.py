"""Drift replay on SYNTHETIC data: what each update strategy costs and gains around a known change.

One tenant changes level inside the replayed period, the other does not and measures false alerts.
The detectors see matured losses only; the day of the change is used for scoring, never by a strategy.
"""

import time
from concurrent.futures import ProcessPoolExecutor
from datetime import date, timedelta
from typing import Any

import numpy as np

from chronos_x.chronos.interfaces import Forecaster, History
from chronos_x.chronos.selection.origins import history_as_of
from chronos_x.core.clock import origin_instant
from chronos_x.core.config import load_config
from chronos_x.evaluation.benchmark import Study, _save, environment, prepare, protocol, studies
from chronos_x.evaluation.metrics import seasonal_scale
from chronos_x.fixtures.generate import local_tenants
from chronos_x.janus.jobs import analyse, fit_strategy
from chronos_x.janus.trace import LEVELS, Scored, daily_mean, trace

PAST_GAP = 60  # days between the withheld past-regime block and the start of the replay


def without_block(h: History, start: date, days: int) -> History:
    values = h.values.copy()
    i = h.index(start)
    values[i : i + days] = np.nan
    return History(h.start, values, h.censored, h.exog)


def replay(st: Study, p: dict[str, Any], name: str, strategy: str, updates: list[date]) -> dict[str, Any]:  # fmt: skip
    """Daily origins through the final period; the model is updated on the evenings in `updates`."""
    n = p["final_evaluation_days"]
    first = st.start + timedelta(st.days - n - 1)
    evenings = [first + timedelta(i) for i in range(n - 1)]
    block = p["drift"]["past_regime_days"]
    past = first - timedelta(PAST_GAP + block)

    def visible(o: date) -> History:
        return without_block(history_as_of(st.ledger, origin_instant(o), st.exog), past, block)

    history = visible(first)
    scale = seasonal_scale(history.labels()) or 1.0

    def old_regime(m: Forecaster) -> float:
        rows = trace(st.key, m, st.ledger, st.exog, [past + timedelta(i) for i in range(-1, block - 1)],
                     st.cutoff, scale)  # fmt: skip
        return float(np.mean([r.scaled_wis for r in rows if r.status == "ok"]))  # type: ignore[arg-type]

    def fitted(how: str, h: History, base: Forecaster | None) -> Forecaster:
        m = fit_strategy(how, name, h, st.seed, "local", base)
        m.predict([h.last + timedelta(1)], LEVELS)  # tree models train on first use: count it
        return m

    t0 = time.perf_counter()
    model = fitted("expanding", history, None)
    fit = time.perf_counter() - t0
    before = old_regime(model)
    cuts = [u for u in updates if first < u < evenings[-1]]
    rows: list[Scored] = []
    added = 0.0
    for start, stop in zip([first, *cuts], [*cuts, evenings[-1] + timedelta(1)], strict=True):
        if start != first:
            model.rebase(visible(start))
            t0 = time.perf_counter()
            model = fitted(strategy, visible(start), model)
            added += time.perf_counter() - t0
        rows += trace(st.key, model, st.ledger, st.exog, [o for o in evenings if start <= o < stop],
                      st.cutoff, scale, leads=(1, 7))  # fmt: skip
    return {"rows": rows, "first_fit": fit, "added": added, "updates": len(cuts),
            "past_before": before, "past_after": old_regime(model)}  # fmt: skip


def recovery(rows: list[Scored], change: date, factor: float, window: int) -> int | None:
    """Days from the change until a trailing mean loss is back within `factor` of its earlier mean."""
    daily = daily_mean([r for r in rows if r.lead == 1], "scaled_wis")
    normal = float(np.mean([v for d, v in daily if d < change]))
    after = [(d, v) for d, v in daily if d >= change]
    for i in range(window, len(after) + 1):
        if np.mean([v for _, v in after[i - window : i]]) <= factor * normal:
            return (after[i - 1][0] - change).days
    return None


def _mean(rows: list[Scored], lead: int, since: date, until: date) -> float | None:
    v = [r.scaled_wis for r in rows if r.status == "ok" and r.lead == lead and since <= r.target < until]  # fmt: skip
    return round(float(np.mean(v)), 4) if v else None  # type: ignore[arg-type]


def run(profile: str) -> dict[str, Any]:
    cfg = load_config(profile)
    p, digest = protocol(cfg)
    prepare(profile, digest, "drift")
    d, drift = p["drift"], load_config("drift")
    env, sts, t0 = environment(), studies(cfg, p), time.perf_counter()
    start, days, n = cfg["start"], cfg["days"], p["final_evaluation_days"]
    first, end = start + timedelta(days - n - 1), start + timedelta(days)
    change = {t.slug: start + timedelta(t.regime_day) for t in local_tenants(days, cfg.get("hotels", 12))}  # fmt: skip
    groups: dict[str, list[Study]] = {}
    for st in sts:
        groups.setdefault(st.tenant, []).append(st)
    out: dict[str, Any] = {
        "label": "SYNTHETIC data with a known change", "profile": profile, "protocol_digest": digest,
        "models": {"trees": d["model"], "neural": d["neural"]}, "tenants": {}, "strategies": [],
    }  # fmt: skip
    raw: dict[tuple[str, str], list[dict[str, Any]]] = {}
    with ProcessPoolExecutor(cfg["processes"]) as pool:

        def sweep(tenant: str, label: str, name: str, strategy: str, updates: list[date], members: list[Study]) -> None:  # fmt: skip
            jobs = [pool.submit(replay, st, p, name, strategy, updates) for st in members]
            raw[tenant, label] = [j.result() for j in jobs]
            print(f"{tenant}: {label} after {time.perf_counter() - t0:.0f} s", flush=True)

        monthly = [first + timedelta(i) for i in range(p["adaptive_refit_days"], n, p["adaptive_refit_days"])]  # fmt: skip
        for tenant, members in groups.items():
            sweep(tenant, "never updated", d["model"], "expanding", [], members)
            pooled = [r for x in raw[tenant, "never updated"] for r in x["rows"] if r.lead == 1]
            found = analyse(pooled, drift, drift["reference_days"])
            alarms = [date.fromisoformat(a["period"]) for a in found["alarms"]]
            shift = change[tenant]
            inside = first < shift < end
            real = [a for a in alarms if inside and a >= shift]
            alarm = min(alarms) if alarms else None
            out["tenants"][tenant] = {
                "role": "changes level" if inside else "stable control", "change": str(shift) if inside else None,
                "alarms": found["alarms"], "persistent_since": found["degraded_on"], "threshold": found["threshold"],
                "tested_days": found["tested_days"], "false_alarms": len(alarms) - len(real),
                "detection_delay_days": (min(real) - shift).days if real else None,
                "missed": inside and not real,
            }  # fmt: skip
            # An alarm raised by day t's loss is known the evening after its label arrives.
            react = [] if alarm is None else [alarm + timedelta(2 + i) for i in range(0, 90, p["adaptive_refit_days"])]  # fmt: skip
            react = react[: drift["max_retrains"]]
            sweep(tenant, "monthly refit", d["model"], "expanding", monthly, members)
            if react:
                sweep(tenant, "refit on alarm, all data", d["model"], "expanding", react, members)
                sweep(tenant, "refit on alarm, last 120 days", d["model"], "recent", react, members)
            few = [s for s in members if s.neural]
            if few:
                sweep(tenant, "neural, never updated", d["neural"], "expanding", [], few)
                if react:
                    sweep(tenant, "neural, replay on alarm", d["neural"], "replay", react, few)
            for (t, label), xs in raw.items():
                if t != tenant:
                    continue
                rows = [r for x in xs for r in x["rows"]]
                split = shift if inside else end
                out["strategies"].append({
                    "tenant": tenant, "strategy": label, "series": len(xs), "updates": xs[0]["updates"],
                    "before_change": {f"lead_{k}": _mean(rows, k, first, split) for k in (1, 7)},
                    "after_change": {f"lead_{k}": _mean(rows, k, split, end) for k in (1, 7)} if inside else None,
                    "recovery_days": recovery(rows, shift, d["recovery_factor"], d["recovery_window"]) if inside else None,
                    "past_regime_loss": round(float(np.mean([x["past_after"] for x in xs])), 4),
                    "forgetting": round(float(np.mean([x["past_after"] - x["past_before"] for x in xs])), 4),
                    "first_fit_seconds": round(sum(x["first_fit"] for x in xs), 1),
                    "update_seconds": round(sum(x["added"] for x in xs), 1)})  # fmt: skip
    out |= {"wall_seconds": round(time.perf_counter() - t0, 1), "environment": env}
    _save(profile, "drift", out, [])
    return out

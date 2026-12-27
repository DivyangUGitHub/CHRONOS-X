"""Hotel, region and total forecasts on SYNTHETIC data: independent, summed from hotels, or MinT.

One frozen fit per node before the calibration phase. Calibration errors estimate the MinT covariance;
the final period is scored against hidden demand, because a sum of sales is censored almost daily.
Regional and total models learn from those sums of sales: nobody could observe more.
"""

import json
from concurrent.futures import ProcessPoolExecutor
from datetime import timedelta
from typing import Any

import numpy as np

from chronos_x.chronos.interfaces import History
from chronos_x.chronos.registry import models
from chronos_x.chronos.selection.origins import history_as_of
from chronos_x.chronos.uncertainty.scenarios import mint, summing_matrix
from chronos_x.core.clock import origin_instant
from chronos_x.core.config import load_config
from chronos_x.core.settings import ROOT
from chronos_x.evaluation.benchmark import Study, phases, prepare, protocol, studies
from chronos_x.evaluation.metrics import seasonal_scale
from chronos_x.janus.promotion import block_bootstrap

HORIZON = 7


def node_history(members: list[Study], origin: Any) -> History:
    """A hotel as it is, or the daily sum over hotels where all of them reported."""
    hs = [history_as_of(m.ledger, origin_instant(origin)) for m in members]
    if len(hs) == 1:
        return hs[0]
    start, last = max(h.start for h in hs), min(h.last for h in hs)
    n = (last - start).days + 1
    total = np.sum([h.values[h.index(start) :][:n] for h in hs], axis=0)
    return History(start, total, np.zeros(n, bool))


def run_node(
    members: list[Study], model: str, p: dict[str, Any]
) -> tuple[np.ndarray, np.ndarray, float]:
    """Median forecasts (origins, leads) for the calibration and final phases, and the error scale."""
    ph = phases(members[0].start, members[0].days, HORIZON, p)
    first = node_history(members, ph["calibration"][0])
    m = models("local")[model](members[0].seed)
    m.fit(first, HORIZON + 8)
    out = []
    for phase in ("calibration", "holdout"):
        rows = []
        for o in ph[phase]:
            m.rebase(node_history(members, o))
            rows.append(m.predict([o + timedelta(k) for k in range(1, HORIZON + 1)], (0.5,))[:, 0])
        out.append(np.array(rows))
    return out[0], out[1], seasonal_scale(first.labels()) or 1.0


def run(profile: str, model: str = "lightgbm") -> dict[str, Any]:
    cfg = load_config(profile)
    p, digest = protocol(cfg)
    prepare(profile, digest, "hierarchy")
    groups: dict[str, list[Study]] = {}
    for st in studies(cfg, p):
        groups.setdefault(st.tenant, []).append(st)
    out: dict[str, Any] = {"label": "SYNTHETIC data, scored against hidden demand", "profile": profile,
                           "protocol_digest": digest, "model": model, "horizon": HORIZON, "tenants": {}}  # fmt: skip
    with ProcessPoolExecutor(cfg["processes"]) as pool:
        for tenant, sites in groups.items():
            s, top = summing_matrix([x.region for x in sites])
            nodes = [[x for x, use in zip(sites, row, strict=True) if use] for row in s]
            got = list(pool.map(run_node, nodes, [model] * len(nodes), [p] * len(nodes)))
            cal, base, scale = (np.stack([g[i] for g in got]) for i in range(3))
            ph = phases(sites[0].start, sites[0].days, HORIZON, p)
            seen = [history_as_of(x.ledger, origin_instant(ph["holdout"][0])) for x in sites]
            days = lambda o: [o + timedelta(k) for k in range(1, HORIZON + 1)]  # noqa: E731
            sold = np.array([[[h.values[h.index(t)] if t <= h.last else np.nan for t in days(o)]
                              for o in ph["calibration"]] for h in seen])  # fmt: skip
            errors = (np.tensordot(s, sold, 1) - cal).reshape(len(s), -1).T
            errors = errors[np.isfinite(errors).all(axis=1)]
            truth = np.tensordot(
                s, [[[x.truth[t] for t in days(o)] for o in ph["holdout"]] for x in sites], 1
            )
            flat = base.reshape(len(s), -1)
            plans = {"independent": base, "bottom_up": np.tensordot(s, base[len(top) :], 1),
                     "mint": mint(flat, s, errors).reshape(base.shape)}  # fmt: skip
            level = {"total": slice(0, 1), "region": slice(1, len(top)), "hotel": slice(len(top), None)}  # fmt: skip
            err = {k: np.abs(v - truth) / scale[:, None, None] for k, v in plans.items()}
            table = []
            for name, part in level.items():
                for k in plans:
                    diff = (err[k][part] - err["bottom_up"][part]).mean(axis=(0, 2))
                    lo, hi = block_bootstrap(diff, 1, p["bootstrap_samples"])
                    table.append({"level": name, "method": k, "mase": round(float(err[k][part].mean()), 4),
                                  "vs_bottom_up": [round(lo, 4), round(hi, 4)]})  # fmt: skip
            gap = np.abs(base[0] - base[len(top) :].sum(axis=0)) / base[0]
            out["tenants"][tenant] = {"nodes": len(s), "origins": len(ph["holdout"]), "error_rows": len(errors),
                                      "independent_total_disagrees_by": round(float(gap.mean()), 4), "table": table}  # fmt: skip
    path = ROOT / "docs" / "benchmarks" / f"{profile}-hierarchy.json"
    path.write_text(json.dumps(out, indent=1) + "\n", encoding="utf-8", newline="\n")
    print(json.dumps(out["tenants"], indent=1))
    return out

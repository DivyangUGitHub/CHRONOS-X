"""Challenger versus champion on identical shadow days. Too little evidence means HOLD, and a
challenger that is worse on a safety rule is REJECTED whatever its average."""

from collections.abc import Sequence
from typing import Any

import numpy as np

from chronos_x.janus.trace import Scored


def block_bootstrap(
    diff: np.ndarray, block: int, samples: int, seed: int = 42
) -> tuple[float, float]:
    """95% moving-block interval for the mean of a daily difference series."""
    n = len(diff)
    rng = np.random.default_rng(seed)
    starts = rng.integers(0, max(1, n - block + 1), (samples, -(-n // block)))
    idx = (starts[:, :, None] + np.arange(min(block, n))).reshape(samples, -1)[:, :n]
    lo, hi = np.quantile(diff[idx].mean(axis=1), [0.025, 0.975])
    return float(lo), float(hi)


def compare(
    champion: Sequence[Scored], challenger: Sequence[Scored], rules: dict[str, Any],
    fit_seconds: float,
) -> dict[str, Any]:  # fmt: skip
    key = lambda r: (r.series, r.target, r.lead)  # noqa: E731
    a = {key(r): r for r in champion if r.status == "ok"}
    b = {key(r): r for r in challenger if r.status == "ok"}
    keys = sorted(a.keys() & b.keys())
    out: dict[str, Any] = {"pairs": len(keys), "rules": rules, "fit_seconds": round(fit_seconds, 2)}
    if len(keys) < rules["min_pairs"]:
        return out | {"decision": "HOLD", "reasons": [
            f"{len(keys)} matured pairs; the protocol needs {rules['min_pairs']}"]}  # fmt: skip
    x = np.array([a[k].scaled_wis for k in keys], float)
    y = np.array([b[k].scaled_wis for k in keys], float)
    days = sorted({k[1] for k in keys})
    at = np.array([days.index(k[1]) for k in keys])
    daily = np.array([(y - x)[at == i].mean() for i in range(len(days))])
    lo, hi = block_bootstrap(daily, rules["block_days"], rules["bootstrap_samples"])
    change = float(y.mean() / x.mean() - 1) if x.mean() > 0 else 0.0
    segments = {}
    for s in sorted({k[0] for k in keys}):
        m = np.array([k[0] == s for k in keys])
        segments[s] = round(float(y[m].mean() / x[m].mean() - 1), 4) if x[m].mean() > 0 else 0.0
    cover = {"champion": float(np.mean([a[k].covered_80 for k in keys])),
             "challenger": float(np.mean([b[k].covered_80 for k in keys]))}  # fmt: skip
    worst = max(segments, key=lambda s: segments[s])
    unsafe, weak = [], []
    if change > 0:
        unsafe.append(f"challenger is worse on the primary metric ({change:+.1%})")
    if cover["challenger"] < rules["coverage_floor"]:
        unsafe.append(f"80% interval covered {cover['challenger']:.0%}, below {rules['coverage_floor']:.0%}")  # fmt: skip
    if segments[worst] > rules["max_segment_regression"]:
        unsafe.append(f"{worst} is {segments[worst]:+.1%} worse")
    if fit_seconds > rules["max_fit_seconds"]:
        unsafe.append("training exceeded its time budget")
    if change > -rules["min_improvement"]:
        weak.append(f"improvement {-change:.1%} is below the required {rules['min_improvement']:.0%}")  # fmt: skip
    if hi >= 0:
        weak.append(f"95% interval of the daily difference [{lo:.3f}, {hi:.3f}] includes zero")
    decision = "REJECT" if unsafe else "HOLD" if weak else "REVIEW"
    return out | {
        "decision": decision, "reasons": unsafe + weak or ["all promotion rules are met"],
        "metric": {"champion": round(float(x.mean()), 4), "challenger": round(float(y.mean()), 4),
                   "relative_change": round(change, 4), "daily_difference_ci": [round(lo, 4), round(hi, 4)],
                   "independent_blocks": len(days) // rules["block_days"]},
        "coverage_80": {k: round(v, 3) for k, v in cover.items()}, "segments": segments,
        "shadow": [str(days[0]), str(days[-1])],
    }  # fmt: skip

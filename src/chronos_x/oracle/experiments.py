"""A/B laboratory. SIMULATION ONLY: kitchens, demand and effects are generated.

Whole kitchen clusters are randomized, because sites that share a kitchen share capacity and would
interfere. The unit of analysis is the cluster mean, so the interval is cluster-robust by
construction. The design is fixed before any outcome exists; its digest is stored with the results.
"""

import math
from dataclasses import asdict, dataclass
from typing import Any

import numpy as np
from scipy import stats

ARMS = ("control", "treatment")
SRM_ALPHA = 0.001


@dataclass(frozen=True)
class Design:
    control_policy: str = "median"
    treatment_policy: str = "cost_aware"
    baseline_loss: float = 9000.0  # expected daily loss per cluster, minor units
    cluster_sd: float = 1500.0  # between-cluster SD of mean loss, from a pilot
    mde: float = 900.0
    alpha: float = 0.05
    power: float = 0.8
    days: int = 28
    shortage_cost: int = 600
    excess_cost: int = 250
    demand_mean: float = 120.0
    forecast_cv: float = 0.18
    sites_per_cluster: int = 3
    seed: int = 42
    clusters_per_arm: int | None = None  # None: from the power calculation
    missing_rate: float = 0.02
    # Fault injection used to prove the validity gates.
    broken_assignment: float = 0.0  # share of treatment clusters silently lost
    looks: int = 1  # fixed horizon; anything else is refused


def clusters_needed(sd: float, mde: float, alpha: float, power: float) -> int:
    z = stats.norm.ppf(1 - alpha / 2) + stats.norm.ppf(power)
    return max(4, math.ceil(2 * (z * sd / mde) ** 2) + 1)  # +1 approximates the t correction


def _quantity(policy: str, mean: np.ndarray, sd: np.ndarray, cu: int, co: int) -> np.ndarray:
    if policy == "fixed_rule":
        return np.round(mean * 0 + mean.mean() * 1.1)
    z = {"median": 0.0, "cost_aware": float(stats.norm.ppf(cu / (cu + co)))}
    if policy not in z:
        raise ValueError(f"unknown policy {policy!r}")
    return np.maximum(0, np.round(mean + z[policy] * sd))


def _simulate_cluster(d: Design, policy: str, rng: np.random.Generator) -> np.ndarray:
    """Daily outcomes of one kitchen: columns loss, waste, shortage."""
    level = d.demand_mean * rng.lognormal(0, 0.15)
    cv = d.forecast_cv * rng.lognormal(0, 0.1)
    shape = (d.days, d.sites_per_cluster)
    mean = level * (1 + 0.2 * np.sin(2 * np.pi * np.arange(d.days) / 7))[:, None] * np.ones(shape)
    demand = np.maximum(0, np.round(rng.normal(mean, cv * mean)))
    q = _quantity(policy, mean, cv * mean, d.shortage_cost, d.excess_cost)
    waste, short = np.maximum(q - demand, 0), np.maximum(demand - q, 0)
    loss = d.excess_cost * waste + d.shortage_cost * short
    return np.stack([loss.sum(1), waste.sum(1), short.sum(1)], axis=1)


def _welch(a: np.ndarray, b: np.ndarray, alpha: float) -> dict[str, float]:
    va, vb = a.var(ddof=1) / len(a), b.var(ddof=1) / len(b)
    se = math.sqrt(va + vb)
    diff = float(b.mean() - a.mean())
    if se == 0:
        return {"effect": diff, "low": diff, "high": diff, "p": 1.0 if diff == 0 else 0.0, "se": 0.0}  # fmt: skip
    df = (va + vb) ** 2 / (va**2 / (len(a) - 1) + vb**2 / (len(b) - 1))
    half = float(stats.t.ppf(1 - alpha / 2, df)) * se
    p = float(2 * stats.t.sf(abs(diff / se), df))
    return {"effect": diff, "low": diff - half, "high": diff + half, "p": p, "se": se}


def holm(ps: dict[str, float]) -> dict[str, float]:
    out, running = {}, 0.0
    for i, (k, p) in enumerate(sorted(ps.items(), key=lambda kv: kv[1])):
        running = max(running, min(1.0, (len(ps) - i) * p))
        out[k] = running
    return out


def run(d: Design) -> dict[str, Any]:
    if d.looks != 1:
        raise ValueError("the stopping rule is a single fixed-horizon analysis")
    n = d.clusters_per_arm or clusters_needed(d.cluster_sd, d.mde, d.alpha, d.power)
    root = np.random.SeedSequence(d.seed)
    assign_seed, miss_seed, *cluster_seeds = root.spawn(2 + 2 * n)
    labels = np.random.default_rng(assign_seed).permutation(np.repeat(ARMS, n))
    miss = np.random.default_rng(miss_seed)
    policy = {"control": d.control_policy, "treatment": d.treatment_policy}
    means: dict[str, list[np.ndarray]] = {a: [] for a in ARMS}
    missing, observed = dict.fromkeys(ARMS, 0), dict.fromkeys(ARMS, 0)
    paired = []
    for arm, seed in zip(labels.tolist(), cluster_seeds, strict=True):
        if arm == "treatment" and miss.random() < d.broken_assignment:
            continue
        y = _simulate_cluster(d, policy[arm], np.random.default_rng(seed))
        gone = miss.random(d.days) < d.missing_rate
        missing[arm] += int(gone.sum())
        observed[arm] += int((~gone).sum())
        if (~gone).any():
            means[arm].append(y[~gone].mean(axis=0))
        # Paired replay: both policies on the same random numbers for this cluster.
        both = [_simulate_cluster(d, policy[a], np.random.default_rng(seed))[:, 0].mean() for a in ARMS]  # fmt: skip
        paired.append(both[1] - both[0])
    a, b = (np.array(means[x]) for x in ARMS)
    counts = [len(a), len(b)]
    srm_p = float(stats.chisquare(counts).pvalue)
    miss_table = np.array([[missing[x], observed[x]] for x in ARMS])
    miss_p = float(stats.fisher_exact(miss_table).pvalue)
    primary = _welch(a[:, 0], b[:, 0], d.alpha)
    secondary = {name: _welch(a[:, j], b[:, j], d.alpha) for j, name in ((1, "waste"), (2, "shortage"))}  # fmt: skip
    adjusted = holm({k: v["p"] for k, v in secondary.items()})
    diffs = np.array(paired)
    half = float(stats.t.ppf(1 - d.alpha / 2, len(diffs) - 1)) * diffs.std(ddof=1) / math.sqrt(len(diffs))  # fmt: skip

    blocked = []
    if srm_p < SRM_ALPHA:
        blocked.append(
            f"sample-ratio mismatch: {counts[0]} vs {counts[1]} clusters (p = {srm_p:.2g})"
        )
    if min(counts) < n and srm_p >= SRM_ALPHA:
        blocked.append(f"{2 * n - sum(counts)} randomized cluster(s) have no outcomes")
    if miss_p < 0.01:
        blocked.append(f"missing outcomes differ by arm (p = {miss_p:.2g})")
    if blocked:
        decision = "HOLD"
    elif primary["high"] < 0:
        decision = "RECOMMEND_TREATMENT"
    elif primary["low"] > 0:
        decision = "KEEP_CONTROL"
    else:
        decision = "INCONCLUSIVE"
    return {
        "label": "SIMULATION: generated kitchens and demand",
        "design": asdict(d), "clusters_per_arm": n, "randomization_unit": "kitchen cluster",
        "stopping_rule": "one analysis after all clusters finish",
        "clusters_analysed": dict(zip(ARMS, counts, strict=True)),
        "arm_mean_loss": {"control": float(a[:, 0].mean()), "treatment": float(b[:, 0].mean())},
        "primary": primary | {"metric": "mean daily loss per kitchen (treatment - control)"},
        "secondary": {k: v | {"p_holm": adjusted[k]} for k, v in secondary.items()},
        "paired_replay": {"effect": float(diffs.mean()), "low": float(diffs.mean() - half),
                          "high": float(diffs.mean() + half), "n": len(diffs),
                          "note": "same random numbers under both policies"},
        "validity": {"srm_p": srm_p, "srm_threshold": SRM_ALPHA, "missing": missing, "missing_p": miss_p,
                     "observed_cluster_sd": float(np.sqrt((a[:, 0].var(ddof=1) + b[:, 0].var(ddof=1)) / 2)),
                     "planned_cluster_sd": d.cluster_sd},
        "decision": decision, "blocked_by": blocked,
    }  # fmt: skip

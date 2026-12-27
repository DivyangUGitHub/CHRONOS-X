"""Where the local benchmark's errors come from. Reads its raw rows; writes one JSON file.

Exploratory and after the fact: it explains the result and must not be used to choose a model.
Usage: python scripts/error_analysis.py [profile]
"""

import json
import sys
from datetime import timedelta
from pathlib import Path

import numpy as np
import polars as pl

from chronos_x.chronos.interfaces import QUANTILES
from chronos_x.core.config import load_config
from chronos_x.fixtures.generate import local_tenants
from chronos_x.janus.promotion import block_bootstrap

ROOT = Path(__file__).resolve().parent.parent
profile = sys.argv[1] if len(sys.argv) > 1 else "local"
cfg = load_config(profile)
rows = pl.read_parquet(ROOT / f"data/benchmarks/{profile}-benchmark/forecasts.parquet").filter(
    (pl.col("phase") == "holdout") & (pl.col("horizon") == 7) & (pl.col("track") == "fixed")
)
tau = np.array(QUANTILES)
y, q = rows["y"].to_numpy(), rows.select(f"q{int(100 * t):02d}" for t in QUANTILES).to_numpy()
d = y[:, None] - q
rows = rows.with_columns(
    pl.Series("loss", np.maximum(tau * d, (tau - 1) * d).mean(axis=1)),
    pl.Series("error", y - q[:, QUANTILES.index(0.5)]),
    pl.Series("inside", (q[:, 1] <= y) & (y <= q[:, -2])),
    pl.col("series").str.split("-").list.first().alias("tenant"),
)
naive = rows.filter(pl.col("model") == "seasonal_naive").group_by("series").agg(base="loss").with_columns(pl.col("base").list.mean())  # fmt: skip
rows = rows.join(naive, on="series").with_columns(relative=pl.col("loss") / pl.col("base"))


def table(part: pl.DataFrame) -> list[dict]:
    return (
        part.group_by("model")
        .agg(
            relative_loss=pl.col("relative").mean().round(3),
            coverage_80=pl.col("inside").mean().round(3),
            under_forecast=(pl.col("error").mean() / pl.col("y").mean()).round(3),
            rows=pl.len(),
        )
        .sort("relative_loss")
        .to_dicts()
    )


def versus(part: pl.DataFrame, a: str, b: str) -> list[float]:
    m = part.group_by("origin", "model").agg(pl.col("relative").mean()).pivot("model", index="origin").sort("origin")  # fmt: skip
    diff = (m[a] - m[b]).to_numpy()
    return [round(float(x), 4) for x in (diff.mean(), *block_bootstrap(diff, 1, 2000))]


out: dict = {"note": "exploratory; loss relative to the seasonal naive on the same series, horizon 7, frozen parameters"}  # fmt: skip
for t in local_tenants(cfg["days"], cfg.get("hotels", 12)):
    part = rows.filter(pl.col("tenant") == t.slug)
    change = cfg["start"] + timedelta(t.regime_day)
    out[t.slug] = {"all": table(part), "ensemble_minus_ets": versus(part, "ensemble_weighted", "ets"),
                   "ensemble_minus_lightgbm": versus(part, "ensemble_weighted", "lightgbm")}  # fmt: skip
    if part["target"].min() < change <= part["target"].max():
        out[t.slug] |= {"change": str(change), "before": table(part.filter(pl.col("target") < change)),
                        "after": table(part.filter(pl.col("target") >= change))}  # fmt: skip
out["both"] = {k: versus(rows, "ensemble_weighted", m) for k, m in
               (("ensemble_minus_ets", "ets"), ("ensemble_minus_lightgbm", "lightgbm"))}  # fmt: skip
path = ROOT / f"docs/benchmarks/{profile}-error-analysis.json"
path.write_text(json.dumps(out, indent=1) + "\n", encoding="utf-8", newline="\n")
print(f"wrote {path.relative_to(ROOT)}")

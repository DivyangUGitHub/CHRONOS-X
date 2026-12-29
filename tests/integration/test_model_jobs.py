from typing import Any

import pytest

from tests.conftest import finished, submit

pytestmark = pytest.mark.postgres


def test_every_registered_model_runs_through_the_job(north: Any) -> None:
    from chronos_x.worker.dispatch import MODELS

    done = finished(north, submit(north, models=list(MODELS), budget="smoke"))
    out = done["result"]["models"]
    assert set(MODELS) <= set(out) and done["result"]["failures"] == []
    assert len({v["n"] for v in out.values()}) == 1  # all scored on the same rows
    assert all(v["backtest_fit_seconds"] >= 0 for v in out.values())


def test_ensembles_are_scored_out_of_fold_and_forecast(north: Any) -> None:
    run = submit(north, models=["seasonal_naive", "trailing_mean", "gbt_quantile"], ensembles=True,
                 horizon_days=7, backtest_origins=4)  # fmt: skip
    done = finished(north, run)
    blends = {"ensemble_equal", "ensemble_weighted", "ensemble_selector"}
    assert blends <= set(done["result"]["models"])
    (weights,) = done["result"]["ensemble_weights"].values()
    assert sum(weights.values()) == pytest.approx(1, abs=0.01) and min(weights.values()) >= 0
    pts = north.get(f"/forecasts/{run['id']}/points",
                    params={"series_id": run["params"]["series_ids"][0]}).json()["models"]  # fmt: skip
    assert blends <= set(pts) and all(len(rows) == 7 for rows in pts.values())

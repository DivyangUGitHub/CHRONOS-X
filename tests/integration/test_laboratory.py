"""Joint scenarios, hierarchy, policy comparison, registered experiments and backtest folds."""

import uuid
from typing import Any

import pytest

from tests.conftest import finished

pytestmark = pytest.mark.postgres


def post(api: Any, path: str, **body: Any) -> Any:
    return api.post(path, headers={"idempotency-key": f"l-{uuid.uuid4()}"}, json=body)


@pytest.fixture(scope="module")
def run(north: Any) -> dict[str, Any]:
    snap = north.post("/snapshots", json={}).json()["id"]
    r = post(north, "/forecasts", snapshot_id=snap, models=["seasonal_naive", "trailing_mean"],
             backtest_origins=2, horizon_days=5)  # fmt: skip
    return finished(north, r.json())


def day(north: Any, run: dict[str, Any], i: int = 0) -> str:
    q = {"series_id": run["params"]["series_ids"][0]}
    pts = north.get(f"/forecasts/{run['id']}/points", params=q).json()["models"]["trailing_mean"]
    return pts[i]["target_date"]


def test_scenario_respects_capacity_and_is_repeatable(north: Any, run: dict[str, Any]) -> None:
    body = {"run_id": run["id"], "model": "trailing_mean", "target_date": day(north, run),
            "shortage_cost": 600, "excess_cost": 250}  # fmt: skip
    free = north.post("/scenarios", json=body)
    assert free.status_code == 201, free.text
    free = free.json()
    total = sum(s["quantity"] for s in free["sites"])
    cap = int(total * 0.8)
    tight = north.post("/scenarios", json=body | {"capacity": cap}).json()
    again = north.post("/scenarios", json=body | {"capacity": cap}).json()
    assert sum(s["quantity"] for s in tight["sites"]) <= cap
    assert tight["expected_loss"] >= free["expected_loss"]
    assert [s["quantity"] for s in tight["sites"]] == [s["quantity"] for s in again["sites"]]
    assert tight["unconstrained"]["breaks"]


def test_infeasible_scenario_explains_itself(north: Any, run: dict[str, Any]) -> None:
    body = {"run_id": run["id"], "model": "trailing_mean", "target_date": day(north, run),
            "shortage_cost": 600, "excess_cost": 250, "capacity": 10,
            "sites": {"hotel-01": {"min_qty": 50}}}  # fmt: skip
    out = north.post("/scenarios", json=body).json()
    assert out["status"] == "INFEASIBLE" and out["reasons"]
    assert all(s["quantity"] is None for s in out["sites"])
    assert north.post("/scenarios", json=body | {"sites": {"nowhere": {}}}).status_code == 422
    assert north.post("/scenarios", json=body | {"target_date": "2030-01-01"}).status_code == 422


def test_what_if_reports_baseline_beside_changed_plan(north: Any, run: dict[str, Any]) -> None:
    out = north.post("/scenarios", json={
        "run_id": run["id"], "model": "trailing_mean", "target_date": day(north, run),
        "shortage_cost": 600, "excess_cost": 250, "demand_change": 0.2}).json()  # fmt: skip
    assert all(s["quantity"] > s["baseline_quantity"] for s in out["sites"])


def test_hierarchy_adds_up_and_marginals_do_not(north: Any, run: dict[str, Any]) -> None:
    h = north.get(f"/forecasts/{run['id']}/hierarchy", params={"model": "trailing_mean"}).json()
    nodes = {n["node"]: n["rows"][0] for n in h["nodes"]}
    total = next(v for k, v in nodes.items() if k.lower() == "total")
    parts = [v for k, v in nodes.items() if k.lower() != "total"]
    assert sum(p["sum_of_marginals"]["0.9"] for p in parts) == pytest.approx(total["sum_of_marginals"]["0.9"], abs=1)  # fmt: skip
    # Sites are not perfectly dependent, so the honest total upper quantile is below the naive sum.
    assert total["q"]["0.9"] < total["sum_of_marginals"]["0.9"]


def test_backtest_keeps_folds(north: Any, run: dict[str, Any]) -> None:
    r = post(north, "/backtests", snapshot_id=run["params"]["snapshot_id"], models=["trailing_mean"],
             backtest_origins=3, horizon_days=4)  # fmt: skip
    done = finished(north, r.json())
    assert "folds" not in done["result"] and done["result"]["models"]["trailing_mean"]["n"] > 0
    f = north.get(f"/runs/{done['id']}/folds", params={"series": "hotel-01", "model": "trailing_mean"}).json()  # fmt: skip
    assert len(f["folds"]) == 3
    assert all(t > x["origin"] for x in f["folds"] for t in x["targets"])
    assert north.get(f"/runs/{done['id']}/folds", params={"series": "x", "model": "y"}).status_code == 404  # fmt: skip


def test_policy_comparison_scores_every_policy_on_the_same_days(north: Any, run: dict[str, Any]) -> None:  # fmt: skip
    r = post(north, "/policy-comparisons", snapshot_id=run["params"]["snapshot_id"], models=["trailing_mean"],
             backtest_origins=2, capacity=450)  # fmt: skip
    out = finished(north, r.json())["result"]
    assert "SIMULATION" in out["label"] and out["days"] > 0
    assert {x["days"] for x in out["table"]} == {out["days"]}
    assert {x["policy"] for x in out["table"]} == {
        "fixed_rule", "naive_point", "median", "cost_aware", "constrained_stochastic"}  # fmt: skip
    assert all(x["mean_regret"] >= 0 for x in out["table"])


def test_experiment_is_registered_before_analysis(login: Any, north: Any) -> None:
    body = {"hypothesis": "Cost-aware preparation lowers mean loss per kitchen.", "seed": 7}
    r = post(north, "/experiments", **body)
    assert r.status_code == 202, r.text
    assert north.get(f"/experiments/{r.json()['id']}/results").status_code == 409
    done = finished(north, r.json())
    out = north.get(f"/experiments/{done['id']}/results").json()
    assert out["hypothesis"] == body["hypothesis"] and out["decision"]
    assert out["registered_at"] < out["analysed_at"] and len(out["design_digest"]) == 64
    assert login("viewer@northwind.demo").post("/experiments", headers={"idempotency-key": "viewer-123"}, json=body).status_code == 403  # fmt: skip


def test_simulated_workspace_refuses_manual_outcomes(north: Any, run: dict[str, Any]) -> None:
    sid = run["params"]["series_ids"][0]
    body = {"run_id": run["id"], "series_id": sid, "model": "trailing_mean", "target_date": day(north, run),
            "shortage_cost": 600, "excess_cost": 250, "chosen_qty": 100}  # fmt: skip
    plan = north.post("/plans", headers={"idempotency-key": f"p-{uuid.uuid4()}"}, json=body)
    if plan.status_code in (200, 201):
        r = north.post("/outcomes", json={"plan_id": plan.json()["id"], "demand": 90})
        assert r.json()["error"]["code"] == "simulation_owns_outcomes"
    else:
        pytest.fail(plan.text)

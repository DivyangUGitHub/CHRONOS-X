import os
import subprocess
import sys
import time
import uuid
from typing import Any

import pytest
from sqlalchemy import func, select, text

pytestmark = pytest.mark.postgres


def _queue(api: Any, series_key: str = "hotel-02", **extra: Any) -> dict[str, Any]:
    snap = api.post("/snapshots", json={}).json()
    sid = next(x["id"] for x in api.get("/series").json()["items"] if x["key"] == series_key)
    body = {
        "snapshot_id": snap["id"],
        "series_ids": [sid],
        "horizon_days": 3,
        "backtest_origins": 1,
    } | extra
    r = api.post("/forecasts", headers={"idempotency-key": f"w-{uuid.uuid4()}"}, json=body)
    assert r.status_code == 202, r.text
    return r.json()


def _drain() -> None:
    from chronos_x.worker.main import execute, recover_expired

    recover_expired()
    while execute("drain"):
        pass


def test_stale_worker_cannot_finalize_after_lease_expiry(north: Any) -> None:
    from chronos_x.db.models import Forecast
    from chronos_x.db.session import owner_transaction
    from chronos_x.worker.main import claim, finalize, recover_expired

    _drain()
    run = _queue(north)
    first = claim("worker-a")
    assert first is not None and str(first[0]) == run["id"]
    with owner_transaction() as s:  # worker-a stalls past its lease
        s.execute(
            text("UPDATE runs SET lease_expires_at = now() - interval '1 second' WHERE id = :i"),
            {"i": first[0]},
        )
    assert recover_expired() == 1
    assert north.get(f"/runs/{run['id']}").json()["state"] == "INTERRUPTED"
    second = claim("worker-b")
    assert second is not None and second[4] == first[4] + 1
    assert finalize(first[0], first[1], first[4], "SUCCEEDED", {"by": "a"}) is False
    assert finalize(second[0], second[1], second[4], "SUCCEEDED", {"by": "b"}) is True
    done = north.get(f"/runs/{run['id']}").json()
    assert done["state"] == "SUCCEEDED" and done["result"] == {"by": "b"} and done["attempts"] == 2
    with owner_transaction() as s:
        assert (
            s.scalar(select(func.count()).select_from(Forecast).where(Forecast.run_id == first[0]))
            == 0
        )


def test_forecast_plan_and_simulated_outcome(north: Any) -> None:
    _drain()
    run = _queue(north, horizon_days=7, backtest_origins=2)
    _drain()
    done = north.get(f"/runs/{run['id']}").json()
    assert done["state"] == "SUCCEEDED", done["error"]
    res = done["result"]
    assert set(res["models"]) == {
        "seasonal_naive",
        "gbt_quantile",
        "seasonal_naive+cqr",
        "gbt_quantile+cqr",
    }
    sid = run["params"]["series_ids"][0]
    pts = north.get(f"/forecasts/{run['id']}/points", params={"series_id": sid}).json()
    for rows in pts["models"].values():
        assert len(rows) == 7
        for r in rows:
            qs = [r["q"][k] for k in sorted(r["q"], key=float)]
            assert qs == sorted(qs) and qs[0] >= 0  # T07: monotone, non-negative
    me = north.get("/me").json()["workspace"]
    from datetime import date, timedelta

    target = (date.fromisoformat(me["sim_date"]) + timedelta(1)).isoformat()
    body = {"run_id": run["id"], "series_id": sid, "model": "seasonal_naive", "target_date": target,
            "shortage_cost": 4, "excess_cost": 1}  # fmt: skip
    free = north.post("/plans/preview", json=body).json()
    capped = north.post(
        "/plans/preview", json=body | {"capacity": free["recommended_qty"] - 5}
    ).json()
    assert free["critical_ratio"] == pytest.approx(0.8)
    assert capped["recommended_qty"] == free["recommended_qty"] - 5 and capped["capacity_binding"]
    plan = north.post("/plans", json=body).json()
    assert plan["outcome"] is None
    adv = north.post("/simulation/advance").json()
    realized = next(p for p in adv["realized"] if p["id"] == plan["id"])["outcome"]
    d, q = realized["demand"], plan["chosen_qty"]
    assert realized["waste"] == max(q - d, 0) and realized["shortage"] == max(d - q, 0)
    assert realized["loss"] == 4 * realized["shortage"] + 1 * realized["waste"]
    late = north.post("/plans", json=body)  # the target day has now started
    assert late.status_code == 422 and late.json()["error"]["code"] == "past_target"


def test_crashed_worker_run_resumes_exactly_once(north: Any) -> None:
    from chronos_x.db.models import Forecast
    from chronos_x.db.session import owner_transaction

    _drain()
    run = _queue(north)
    env = os.environ.copy()
    crashed = subprocess.run(  # noqa: S603 - fixed argv, no shell
        [sys.executable, "-m", "chronos_x.cli", "worker", "--once", "--crash-after-progress", "1"],
        env=env, capture_output=True, timeout=120,
    )  # fmt: skip
    assert crashed.returncode == 17
    assert north.get(f"/runs/{run['id']}").json()["state"] == "RUNNING"
    time.sleep(3.5)  # lease (3 s in tests) expires; no heartbeat from the dead process
    resumed = subprocess.run(  # noqa: S603
        [sys.executable, "-m", "chronos_x.cli", "worker", "--once"], env=env, capture_output=True, timeout=300
    )  # fmt: skip
    assert resumed.returncode == 0, resumed.stderr[-2000:]
    done = north.get(f"/runs/{run['id']}").json()
    assert done["state"] == "SUCCEEDED" and done["attempts"] == 2
    events = [e["type"] for e in north.get(f"/runs/{run['id']}/events").json()["events"]]
    assert "interrupted" in events and events[-1] == "succeeded"
    with owner_transaction() as s:
        n = s.scalar(
            select(func.count())
            .select_from(Forecast)
            .where(Forecast.run_id == uuid.UUID(run["id"]))
        )
    assert n == 2 * 3 * 7  # 2 models x 3 days x 7 quantiles, written once


def test_sse_replays_events_after_last_event_id_and_ends(north: Any) -> None:
    _drain()
    run = _queue(north, backtest_origins=0, horizon_days=1)
    _drain()
    with north.c.stream("GET", f"/api/v1/runs/{run['id']}/events",
                        headers={"accept": "text/event-stream"}) as r:  # fmt: skip
        body = "".join(r.iter_text())
    ids = [int(line[4:]) for line in body.splitlines() if line.startswith("id: ")]
    assert ids == sorted(ids) and "event: end" in body
    with north.c.stream("GET", f"/api/v1/runs/{run['id']}/events",
                        headers={"accept": "text/event-stream", "last-event-id": str(ids[0])}) as r:  # fmt: skip
        resumed = [int(x[4:]) for x in "".join(r.iter_text()).splitlines() if x.startswith("id: ")]
    assert resumed == ids[1:]

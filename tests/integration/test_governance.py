"""T10 and T11: training, shadow evidence, separate approval, drift monitoring and rollback."""

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from tests.conftest import finished

pytestmark = pytest.mark.postgres


def post(api: Any, path: str, **body: Any) -> Any:
    return api.post(path, headers={"idempotency-key": f"g-{uuid.uuid4()}"}, json=body)


@pytest.fixture(scope="module")
def people(login: Any, north: Any) -> dict[str, Any]:
    return {k: login(f"{k}@northwind.demo") for k in ("engineer", "reviewer", "admin", "viewer")}


@pytest.fixture(scope="module")
def early(people: dict[str, Any]) -> str:
    """Snapshot before the simulated regime change, so later days can show drift."""
    r = people["engineer"].post("/snapshots", json={"as_of": "2025-12-26T20:00:00Z"})
    assert r.status_code == 201, r.text
    return r.json()["id"]


def challenge(people: dict[str, Any], snapshot: str, model: str, **kw: Any) -> dict[str, Any]:
    r = post(people["engineer"], "/challengers", snapshot_id=snapshot, model=model, budget="smoke", **kw)  # fmt: skip
    assert r.status_code == 202, r.text
    return finished(people["engineer"], r.json())


def versions(api: Any) -> dict[str, Any]:
    return api.get("/models").json()


def test_lifecycle(people: dict[str, Any], early: str, seeded: Any) -> None:
    eng, rev = people["engineer"], people["reviewer"]
    assert post(people["viewer"], "/challengers", snapshot_id=early).status_code == 403
    assert post(eng, "/monitoring").status_code == 409  # nothing approved yet

    # An unshadowed candidate can never be proposed.
    r = post(eng, "/training", snapshot_id=early, model="trailing_mean")
    plain = finished(eng, r.json())["result"]["version_id"]
    assert eng.post(f"/models/{plain}/propose").status_code == 409

    done = challenge(people, early, "ets")
    vid, ev = done["result"]["version_id"], done["result"]["evidence"]
    assert ev["decision"] == "REVIEW", ev
    assert rev.post(f"/models/{vid}/propose").status_code == 403
    a = eng.post(f"/models/{vid}/propose")
    assert a.status_code == 201, a.text
    a = a.json()
    assert eng.post(f"/models/{vid}/propose").json()["error"]["code"] == "already_proposed"

    vote = {"approval_id": a["id"], "decision": "approve", "artifact_digest": a["artifact_digest"],
            "evidence_digest": a["evidence_digest"], "reason": "evidence reviewed"}  # fmt: skip
    assert eng.post("/approvals", json=vote).status_code == 403
    assert rev.post("/approvals", json=vote | {"evidence_digest": "0" * 64}).json()["error"]["code"] == "digest_mismatch"  # fmt: skip

    from sqlalchemy import text

    from chronos_x.db.session import owner_transaction

    def sql(q: str, **kw: Any) -> None:
        with owner_transaction() as s:
            s.execute(text(q), kw)

    sql("UPDATE approvals SET expires_at = :t WHERE id = :i", t=datetime.now(UTC) - timedelta(1), i=a["id"])  # fmt: skip
    assert rev.post("/approvals", json=vote).json()["error"]["code"] == "approval_expired"
    a = eng.post(f"/models/{vid}/propose").json()  # an expired request can be renewed
    vote |= {"approval_id": a["id"]}

    # Evidence edited after the proposal no longer matches the digest that was reviewed.
    sql("UPDATE model_versions SET evidence = evidence || '{\"pairs\": 1}' WHERE id = :i", i=vid)
    assert rev.post("/approvals", json=vote).json()["error"]["code"] == "digest_mismatch"
    sql("UPDATE model_versions SET evidence = evidence || jsonb_build_object('pairs', CAST(:n AS int)) WHERE id = :i",
        n=ev["pairs"], i=vid)  # fmt: skip

    r = rev.post("/approvals", json=vote)
    assert r.status_code == 200 and r.json()["outcome"] == "promoted", r.text
    assert versions(eng)["champion_id"] == vid
    assert rev.post("/approvals", json=vote).json()["error"]["code"] == "already_decided"


def test_champion_forecast_is_pinned_to_its_digest(people: dict[str, Any], north: Any) -> None:
    snap = north.post("/snapshots", json={}).json()["id"]
    r = post(north, "/forecasts", snapshot_id=snap, models=["seasonal_naive"], backtest_origins=1,
             horizon_days=3, champion=True)  # fmt: skip
    done = finished(north, r.json())
    champ = next(v for v in versions(north)["items"] if v["state"] == "CHAMPION")
    assert done["params"]["champion_digest"] == champ["artifact_digest"]
    pts = north.get(f"/forecasts/{done['id']}/points", params={"series_id": done["params"]["series_ids"][0]}).json()  # fmt: skip
    assert len(pts["models"]["champion"]) == 3


def test_monitoring_finds_the_regime_change_and_never_promotes(people: dict[str, Any]) -> None:
    eng = people["engineer"]
    before = versions(eng)["champion_id"]
    out = finished(eng, post(eng, "/monitoring").json())["result"]
    d = eng.get("/drift").json()
    assert out["status"] == "monitoring" and out["tested_days"] > 20
    # The champion re-estimates its level nightly, so the change shows in inputs and coverage, not in a
    # persistent loss increase. That is a warning, not proof of degradation.
    kinds = {(e["detector"], e["kind"]) for e in d["events"]}
    assert ("psi", "input") in kinds and out["degraded_on"] is None
    assert d["state"] == "WATCH" and d["windows"]
    assert versions(eng)["champion_id"] == before
    # Running it again adds no duplicate events.
    finished(eng, post(eng, "/monitoring").json())
    assert len(eng.get("/drift").json()["events"]) == len(d["events"])

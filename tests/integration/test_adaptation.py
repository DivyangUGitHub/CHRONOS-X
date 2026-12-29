"""T11: pause, failed challengers, retraining budget and tenant isolation of the adaptation loop."""

import uuid
from typing import Any

import pytest

from tests.conftest import drain, finished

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


def test_pause_blocks_training_until_a_person_resumes(people: dict[str, Any], early: str) -> None:
    adm, eng = people["admin"], people["engineer"]
    assert adm.post("/adaptation/pause", json={"reason": "kitchen audit"}).json()["state"] == "PAUSED"  # fmt: skip
    assert post(eng, "/challengers", snapshot_id=early, model="trailing_mean").json()["error"]["code"] == "invalid_transition"  # fmt: skip
    assert adm.post("/adaptation/resume", json={"reason": "audit done"}).json()["state"] == "WATCH"


def test_failed_challenger_does_not_wedge_the_state(people: dict[str, Any], early: str) -> None:
    eng = people["engineer"]
    r = post(eng, "/challengers", snapshot_id=early, model="trailing_mean", strategy="replay")
    drain()
    assert eng.get(f"/runs/{r.json()['id']}").json()["state"] == "FAILED"
    assert eng.get("/drift").json()["state"] == "TRAINING"
    done = challenge(people, early, "trailing_mean")  # the next request reconciles, then trains
    assert done["result"]["evidence"]["decision"] in ("REVIEW", "HOLD", "REJECT")
    assert eng.get("/drift").json()["state"] in ("REVIEW", "WATCH")


def test_other_tenant_sees_nothing(people: dict[str, Any], harbor: Any) -> None:
    vid = people["engineer"].get("/models").json()["items"][0]["id"]
    assert (
        harbor.get("/models").json()["items"] == [] and harbor.get("/drift").json()["events"] == []
    )
    assert harbor.post(f"/models/{vid}/propose").status_code in (403, 404)


def test_retraining_budget_is_enforced(people: dict[str, Any], early: str) -> None:
    from sqlalchemy import text

    from chronos_x.db.session import owner_transaction

    with owner_transaction() as s:
        s.execute(text("UPDATE janus_state SET retrains_used = 6, state = 'WATCH'"))
    r = post(people["engineer"], "/challengers", snapshot_id=early, model="trailing_mean")
    assert r.status_code == 429 and r.json()["error"]["code"] == "retrain_budget"

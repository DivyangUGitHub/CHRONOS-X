"""T11: atomic promotion, automatic rollback of a broken bundle and manual rollback.

The mechanics must not depend on which model happens to win, so the test owner writes passing evidence
(with its true digest) onto really trained versions. test_governance.py covers earned evidence.
"""

import json
import uuid
from typing import Any

import pytest

from tests.conftest import DATA_DIR, finished

pytestmark = pytest.mark.postgres


@pytest.fixture(scope="module")
def ctx(login: Any, north: Any) -> dict[str, Any]:
    eng = login("engineer@northwind.demo")
    snap = eng.post("/snapshots", json={}).json()["id"]
    return {"eng": eng, "rev": login("reviewer@northwind.demo"), "snap": snap}


def proposal(ctx: dict[str, Any], model: str) -> tuple[str, dict[str, Any]]:
    from sqlalchemy import text

    from chronos_x.db.session import owner_transaction
    from chronos_x.mlops.artifacts import digest

    eng = ctx["eng"]
    r = eng.post("/challengers", headers={"idempotency-key": f"r-{uuid.uuid4()}"},
                 json={"snapshot_id": ctx["snap"], "model": model, "budget": "smoke"})  # fmt: skip
    assert r.status_code == 202, r.text
    vid = finished(eng, r.json())["result"]["version_id"]
    evidence = {"decision": "REVIEW", "reasons": ["written by the test owner"]}
    with owner_transaction() as s:
        s.execute(text("UPDATE model_versions SET state='SHADOW', evidence=CAST(:e AS jsonb), evidence_digest=:d WHERE id=:i"),
                  {"e": json.dumps(evidence), "d": digest(evidence), "i": vid})  # fmt: skip
        s.execute(text("UPDATE janus_state SET state='REVIEW'"))
    a = eng.post(f"/models/{vid}/propose")
    assert a.status_code == 201, a.text
    a = a.json()
    return vid, {"approval_id": a["id"], "decision": "approve", "reason": "mechanics drill",
                 "artifact_digest": a["artifact_digest"], "evidence_digest": a["evidence_digest"]}  # fmt: skip


def champion(ctx: dict[str, Any]) -> str | None:
    return ctx["eng"].get("/models").json()["champion_id"]


def corrupt(vid: str) -> None:
    from sqlalchemy import text

    from chronos_x.db.session import owner_transaction

    with owner_transaction() as s:
        key = s.execute(text("SELECT artifact_key FROM model_versions WHERE id=:i"), {"i": vid}).scalar_one()  # fmt: skip
    path = next(p for p in (DATA_DIR / "artifacts" / key).rglob("*.safetensors"))
    raw = bytearray(path.read_bytes())
    raw[-1] ^= 1
    path.write_bytes(raw)


def test_broken_first_candidate_leaves_no_champion(ctx: dict[str, Any]) -> None:
    vid, vote = proposal(ctx, "trailing_mean")
    corrupt(vid)
    r = ctx["rev"].post("/approvals", json=vote)
    assert r.status_code == 200 and r.json()["outcome"] == "rolled_back", r.text
    assert champion(ctx) is None


def test_promote_replace_and_roll_back(ctx: dict[str, Any]) -> None:
    rev, eng = ctx["rev"], ctx["eng"]
    first, vote = proposal(ctx, "seasonal_naive")
    assert rev.post("/approvals", json=vote).json()["outcome"] == "promoted"
    r = rev.post(f"/models/{first}/rollback", json={"reason": "nothing older"})
    assert r.json()["error"]["code"] == "no_previous"

    broken, vote = proposal(ctx, "trailing_mean")
    corrupt(broken)
    r = rev.post("/approvals", json=vote).json()
    assert r["outcome"] == "rolled_back" and r["adaptation_state"] == "ROLLED_BACK"
    assert champion(ctx) == first  # the earlier bundle serves on

    second, vote = proposal(ctx, "trailing_mean")
    assert rev.post("/approvals", json=vote).json()["outcome"] == "promoted"
    assert champion(ctx) == second
    assert eng.post(f"/models/{second}/rollback", json={"reason": "not mine"}).status_code == 403
    r = rev.post(f"/models/{second}/rollback", json={"reason": "drill"})
    assert r.status_code == 200 and r.json()["champion"]["id"] == first, r.text
    states = {v["id"]: v["state"] for v in eng.get("/models").json()["items"]}
    assert (states[first], states[second], states[broken]) == ("CHAMPION", "ARCHIVED", "REJECTED")

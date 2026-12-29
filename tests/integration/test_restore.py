"""T15: back up, restore into a disposable database, keep isolation and reproduce a forecast."""

import json
from typing import Any

import pytest

from tests.conftest import finished, submit

pytestmark = pytest.mark.postgres


def test_backup_restores_policies_revocations_and_one_forecast(north: Any, login: Any) -> None:
    from sqlalchemy import text

    from chronos_x import ops
    from chronos_x.db.session import owner_transaction

    run = finished(north, submit(north, models=["trailing_mean", "gbt_quantile"], budget="smoke"))
    login("viewer@northwind.demo").post("/sessions/logout")  # leaves a revoked session behind
    source = ops.backup()
    report = ops.restore_test(source, run["id"])
    assert report["status"] == "PASSED", report
    assert report["policies"] >= 27 and report["revoked_sessions"] >= 1
    assert report["forecast"]["values"] > 0 and report["forecast"]["max_difference"] < 1e-9

    # The run now claims another feature version. Every number still matches, yet it must be reported.
    with owner_transaction() as s:
        s.execute(text("UPDATE runs SET result = jsonb_set(result, '{feature_version}', '\"1\"') WHERE id = :i"),
                  {"i": run["id"]})  # fmt: skip
    with owner_transaction() as s:
        from chronos_x.db.models import Run

        stored = s.get(Run, run["id"])
        assert stored
        again = ops.reproduce(s, stored)
        s.rollback()
    assert again["max_difference"] < 1e-9
    assert any("feature version changed" in p for p in again["problems"])

    (source / "files.tar").write_bytes((source / "files.tar").read_bytes() + b"x")
    with pytest.raises(SystemExit, match="does not match"):
        ops.restore_test(source)
    manifest = json.loads((source / "manifest.json").read_text())
    assert not any("key" in f for f in manifest["files"])


def test_audit_checkpoint_detects_an_edited_event(login: Any, north: Any) -> None:
    from sqlalchemy import text

    from chronos_x.db.session import owner_transaction
    from chronos_x.observability import checkpoints

    auditor = login("auditor@northwind.demo")
    with owner_transaction() as s:
        checkpoints.write(s)
    north.post("/snapshots", json={})  # later events do not disturb the checkpoint
    assert auditor.get("/audit/integrity").json()["status"] == "INTACT"
    with owner_transaction() as s:
        s.execute(text("UPDATE audit_events SET outcome = 'forged' WHERE id = "
                       "(SELECT min(id) FROM audit_events WHERE tenant_id IS NOT NULL AND action = 'import')"))  # fmt: skip
    assert auditor.get("/audit/integrity").json()["status"] == "MODIFIED"
    newest = sorted(checkpoints._dir().glob("*.json"))[-1]
    newest.write_bytes(newest.read_bytes().replace(b'"through"', b'"thr0ugh"'))
    assert auditor.get("/audit/integrity").json()["status"] == "INVALID_CHECKPOINT"

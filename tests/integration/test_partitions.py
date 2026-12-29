import uuid
from typing import Any

import duckdb
import pytest

from chronos_x.analytics.partitions import SUMMARY, connect, write
from chronos_x.db.models import Snapshot
from chronos_x.db.session import owner_transaction


def test_partitions_reproduce_the_snapshot_and_open_nothing_else(north: Any) -> None:
    snap = north.post("/snapshots", json={}).json()
    with owner_transaction() as s:
        row = s.get(Snapshot, uuid.UUID(snap["id"]))
        assert row
        folder = write(s, row)
        assert write(s, row) == folder  # immutable: a second call changes nothing
    assert not list(folder.parent.glob(".*")), "no half-written folder is left"
    db = connect(folder)
    rows = db.execute(SUMMARY).fetchall()
    assert sum(r[1] for r in rows) == snap["row_count"]
    outside = (folder.parent.parent.parent / "demo.csv").as_posix()
    with pytest.raises(duckdb.PermissionException):
        db.execute(f"SELECT * FROM read_csv('{outside}')")  # noqa: S608
    part = next(folder.glob("part-*.parquet"))
    part.write_bytes(part.read_bytes()[:-1] + b"x")
    with pytest.raises(ValueError, match="manifest"):
        connect(folder)

"""T03: shuffled duplicates, corrections, a tombstone and an API restart produce the same snapshot as a
reference ledger built independently from the raw rows."""

import csv
import io
import random
import uuid
from datetime import date, datetime
from typing import Any

import numpy as np
import pytest
from sqlalchemy import select

from chronos_x.db import repositories as repo
from chronos_x.db.models import Tenant
from chronos_x.db.session import owner_transaction
from chronos_x.fixtures.generate import CSV_COLUMNS, SMOKE_TENANTS, generate_series
from chronos_x.ingestion.revisions import Revision, as_of, snapshot_digest

pytestmark = pytest.mark.postgres
CUTOFF = "2025-09-01T20:00:00Z"


def ts(x: str) -> datetime:
    return datetime.fromisoformat(x.replace("Z", "+00:00"))


def _rows() -> list[dict[str, str]]:
    tenant = SMOKE_TENANTS[0]
    data = generate_series(
        tenant.hotels[1], tenant, date(2025, 3, 3), 200, np.random.SeedSequence(3)
    )
    rows = [r | {"series_id": "t03-hotel", "event_id": f"t03-{r['event_id']}"} for r in data.events]
    victim = next(r for r in rows if r["revision"] == "1" and r["period"] == "2025-05-01")
    tomb = {"event_id": "t03-tombstone", "revision": "9", "target": "DELETE",
            "available_at": "2025-06-01T12:00:00Z"}  # fmt: skip
    return [*rows, victim | tomb]


def _csv(rows: list[dict[str, str]]) -> bytes:
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=CSV_COLUMNS, lineterminator="\n")
    w.writeheader()
    w.writerows(rows)
    return buf.getvalue().encode()


def _reference_digest(rows: list[dict[str, str]]) -> str:
    ledger = [
        Revision(r["series_id"], date.fromisoformat(r["period"]), int(r["revision"]),
                 None if r["target"] == "DELETE" else float(r["target"]), ts(r["available_at"]))
        for r in rows
    ]  # fmt: skip
    return snapshot_digest(as_of(ledger, ts(CUTOFF)))


def _upload(api: Any, rows: list[dict[str, str]]) -> dict[str, Any]:
    r = api.post("/imports", files={"file": ("t03.csv", _csv(rows), "text/csv")})
    assert r.status_code == 201, r.text
    return r.json()


def test_t03_shuffled_duplicated_replay_across_restart_matches_reference(
    login: Any, north: Any
) -> None:
    rows = _rows()
    shuffled = random.Random(42).sample(rows, len(rows))
    n = len(shuffled)
    chunks = [
        shuffled[: n // 2],
        shuffled[n // 3 : 3 * n // 4],
        shuffled[2 * n // 3 :],
    ]  # overlapping
    before = login("analyst@northwind.demo")
    for chunk in chunks[:2]:
        assert _upload(before, chunk)["rows_rejected"] == 0
    after = login("analyst@northwind.demo", fresh_app=True)
    last = _upload(after, chunks[2])
    assert last["rows_duplicate"] > 0 and last["rows_rejected"] == 0, last

    snap = after.post("/snapshots", json={"as_of": CUTOFF}).json()
    with owner_transaction() as s:
        tenant_id = s.scalar(select(Tenant.id).where(Tenant.slug == "northwind"))
        pts = repo.snapshot_points(s, tenant_id, uuid.UUID(snap["id"]))
    mine = {k: (r, v) for k, (r, v, _, _) in pts.items() if k[0] == "t03-hotel"}
    assert snapshot_digest(mine) == _reference_digest(rows)
    assert ("t03-hotel", date(2025, 5, 1)) not in mine  # the tombstone retracted that day

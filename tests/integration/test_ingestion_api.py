import io
import json
import threading
import time
from typing import Any

import pyarrow.csv as pacsv
import pyarrow.parquet as pq
import pytest
from sqlalchemy import select

from chronos_x.db import repositories as repo
from chronos_x.db.models import Import, Membership, Tenant
from chronos_x.db.session import owner_transaction

pytestmark = pytest.mark.postgres

HEADER = "event_id,series_id,period,event_at,available_at,revision,target,unit,censored,source\n"


def _event(n: int, revision: int = 1, target: float = 10) -> dict[str, Any]:
    return {"event_id": f"live-{n}-{revision}", "series_id": "live-hotel", "period": f"2026-01-{n:02}",
            "event_at": f"2026-01-{n:02}T10:00:00Z", "available_at": f"2026-01-{n + 1:02}T06:00:00Z",
            "revision": revision, "target": target, "unit": "portions"}  # fmt: skip


def test_live_events_become_visible_at_receipt_not_at_claimed_availability(north: Any) -> None:
    r = north.post("/events/batch", json={"events": [_event(5), _event(6)]})
    assert r.status_code == 201 and r.json()["rows_accepted"] == 2 and r.json()["mode"] == "live"
    sid = next(x["id"] for x in north.get("/series").json()["items"] if x["key"] == "live-hotel")
    now = north.get(f"/series/{sid}/history").json()
    assert len(now["points"]) == 2
    earlier = north.get(f"/series/{sid}/history", params={"as_of": "2026-02-01T00:00:00Z"}).json()
    assert earlier["points"] == []


def test_replay_of_raw_files_reproduces_the_snapshot(north: Any) -> None:
    north.post("/events/batch", json={"events": [_event(7), _event(7, 2, 12), _event(7, 2, 13)]})
    for seed in (1, 2):
        out = north.post("/replays", json={"seed": seed}).json()
        assert (
            out["match"] and out["replay_digest"] == out["snapshot_digest"] and out["rows"] > 1000
        )
    past = north.post("/replays", json={"cutoff": "2026-01-10T20:00:00Z"}).json()
    assert past["match"] and past["rows"] < out["rows"]
    late = north.post("/replays", json={"cutoff": "2030-01-01T00:00:00Z"})
    assert late.json()["error"]["code"] == "future_cutoff"


def test_parquet_upload_and_covariates(north: Any) -> None:
    csv = HEADER + "pq-1,pq-hotel,2026-01-05,2026-01-05T05:30:00Z,2026-01-06T06:00:00Z,1,7,portions,false,pq\n"  # fmt: skip
    buf = io.BytesIO()
    pq.write_table(pacsv.read_csv(io.BytesIO(csv.encode())), buf)
    up = north.post("/imports", files={"file": ("d.parquet", buf.getvalue(), "application/octet-stream")})  # fmt: skip
    assert up.status_code == 201 and up.json()["rows_accepted"] == 1, up.text
    rows = "series_id,name,target_date,value,issued_at\npq-hotel,promo,2026-02-01,1,2026-01-01T00:00:00Z\n"  # fmt: skip
    cov = {"file": ("c.csv", rows.encode(), "text/csv")}
    first = north.post("/imports", params={"kind": "covariates"}, files=cov).json()
    again = north.post("/imports", params={"kind": "covariates"}, files=cov).json()
    assert (first["rows_accepted"], again["rows_accepted"], again["rows_duplicate"]) == (1, 0, 1)
    seeded = [i for i in north.get("/imports").json() if i["filename"].endswith("covariates.csv")]
    assert seeded and seeded[0]["rows_rejected"] == 0


def test_diagnostics_need_raw_access_and_respect_the_clock(north: Any, login: Any) -> None:
    sid = next(x["id"] for x in north.get("/series").json()["items"] if x["key"] == "hotel-01")
    d = north.get(f"/series/{sid}/diagnostics").json()
    assert d["stl"]["seasonal_strength"] > 0.5 and len(d["calendar"]["value"][0]) == 7
    assert d["stationarity"]["kpss"]["null"].endswith("stationary")
    old = north.get(f"/series/{sid}/diagnostics", params={"as_of": "2025-06-01T00:00:00Z"}).json()
    assert old["days"] < d["days"] and old["end"] < "2025-06-01"
    viewer = login("viewer@northwind.demo")
    assert viewer.get(f"/series/{sid}/diagnostics").status_code == 403


def test_two_imports_of_one_new_series_do_not_collide(north: Any) -> None:
    raw = json.dumps([_event(9) | {"series_id": "race-hotel", "event_id": "race-1"}]).encode()
    seen: list[tuple[int, int]] = []

    def load(hold: float) -> None:
        with owner_transaction() as s:
            tenant = s.scalars(select(Tenant).where(Tenant.slug == "northwind")).one()
            actor = s.scalars(
                select(Membership.identity_id).where(Membership.tenant_id == tenant.id)
            )
            i: Import = repo.import_file(
                s, tenant.id, actor.first() or tenant.id, "r.json", raw, "events"
            )
            seen.append((i.rows_accepted, i.rows_duplicate))
            time.sleep(hold)

    first = threading.Thread(target=load, args=(1.5,))
    first.start()
    while not seen:
        time.sleep(0.05)
    load(0)  # meets the first import before it has committed
    first.join()
    assert seen == [(1, 0), (0, 1)]

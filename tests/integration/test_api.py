import threading
import uuid
from typing import Any

import pytest

pytestmark = pytest.mark.postgres

T01_CSV = (
    "event_id,series_id,period,event_at,available_at,revision,target,unit,censored,source\n"
    "t01-r1,t01-hotel,2026-01-05,2026-01-05T05:30:00Z,2026-01-06T06:00:00Z,1,100,portions,false,t01\n"
    "t01-r2,t01-hotel,2026-01-05,2026-01-05T05:30:00Z,2026-01-06T12:00:00Z,2,130,portions,false,t01\n"
)


def _upload(api: Any, body: str, name: str = "t.csv") -> Any:
    return api.post("/imports", files={"file": (name, body.encode(), "text/csv")})


def _series(api: Any, key: str) -> dict[str, Any]:
    return next(x for x in api.get("/series").json()["items"] if x["key"] == key)


def test_t01_snapshots_through_database(north: Any) -> None:
    assert _upload(north, T01_CSV).json()["rows_accepted"] == 2
    sid = _series(north, "t01-hotel")["id"]
    at10 = north.post("/snapshots", json={"as_of": "2026-01-06T10:00:00Z"}).json()
    at13 = north.post("/snapshots", json={"as_of": "2026-01-06T13:00:00Z"}).json()
    h10 = north.get(f"/series/{sid}/history", params={"as_of": "2026-01-06T10:00:00Z"}).json()
    h13 = north.get(f"/series/{sid}/history", params={"as_of": "2026-01-06T13:00:00Z"}).json()
    assert [p["value"] for p in h10["points"]] == [100]
    assert [(p["value"], p["first_value"]) for p in h13["points"]] == [(130, 100)]
    # The earlier report is frozen: re-reading it after the revision gives the same digest.
    assert north.get(f"/snapshots/{at10['id']}").json()["digest"] == at10["digest"]
    assert at10["digest"] != at13["digest"]
    lin = north.get(f"/snapshots/{at10['id']}/lineage").json()["series"]["t01-hotel"]
    assert lin["rows"] == 1 and lin["revised"] == 0


def test_reimport_is_idempotent_and_conflicts_are_quarantined(north: Any) -> None:
    again = _upload(north, T01_CSV).json()
    assert (again["rows_accepted"], again["rows_duplicate"]) == (0, 2)
    changed = _upload(north, T01_CSV.replace(",1,100,", ",1,101,")).json()
    issues = north.get(f"/imports/{changed['id']}/issues").json()["issues"]
    assert changed["rows_accepted"] == 0 and any(i["code"] == "conflict" for i in issues)


def test_sample_import_quarantines_injected_errors(north: Any) -> None:
    imp = next(i for i in north.get("/imports").json() if i["filename"] == "northwind.csv")
    assert imp["status"] == "partial" and imp["rows_rejected"] == 5
    codes = {i["code"] for i in north.get(f"/imports/{imp['id']}/issues").json()["issues"]}
    assert {"invalid_row", "unit_change", "missing_periods", "censored"} <= codes


def test_malformed_file_is_rejected_without_active_rows(north: Any) -> None:
    before = len(north.get("/series").json()["items"])
    r = _upload(north, "a,b\n1,2\n")
    assert r.json()["status"] == "rejected" and r.json()["rows_accepted"] == 0
    assert len(north.get("/series").json()["items"]) == before
    assert _upload(north, "x", name="evil.exe").status_code == 415


def test_oversized_upload_is_refused(north: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    from chronos_x.core.settings import get_settings

    monkeypatch.setattr(get_settings(), "max_upload_bytes", 100)
    r = _upload(north, T01_CSV)
    assert r.status_code == 413 and r.json()["error"]["code"] == "too_large"


def test_tenant_isolation(north: Any, harbor: Any) -> None:
    mine = {x["id"] for x in north.get("/series").json()["items"]}
    theirs = {x["id"] for x in harbor.get("/series").json()["items"]}
    assert mine and theirs and not mine & theirs
    foreign = next(iter(theirs))
    assert north.get(f"/series/{foreign}/history").status_code == 404
    assert north.get(f"/series/{foreign}/profile").status_code == 404
    snap = harbor.post("/snapshots", json={}).json()
    r = north.get(f"/snapshots/{snap['id']}")
    assert r.status_code == 404 and r.json()["error"]["message"] == "snapshot not found"
    missing = north.get(f"/snapshots/{uuid.uuid4()}")
    strip = lambda x: {k: v for k, v in x.json()["error"].items() if k != "trace_id"}  # noqa: E731
    assert missing.status_code == 404 and strip(missing) == strip(r)  # non-enumerating
    sub = north.post(
        "/forecasts",
        headers={"idempotency-key": f"x-{uuid.uuid4()}"},
        json={"snapshot_id": snap["id"]},
    )
    assert sub.status_code == 404


def test_viewer_cannot_forecast_or_read_raw(login: Any, north: Any) -> None:
    viewer = login("viewer@northwind.demo")
    snap = north.post("/snapshots", json={}).json()
    r = viewer.post(
        "/forecasts",
        headers={"idempotency-key": f"v-{uuid.uuid4()}"},
        json={"snapshot_id": snap["id"]},
    )
    assert r.status_code == 403
    sid = _series(north, "hotel-01")["id"]
    assert viewer.get(f"/series/{sid}/history").status_code == 403
    assert viewer.get(f"/series/{sid}/profile").status_code == 200


def test_csrf_and_authentication_required(north: Any, app: Any) -> None:
    from fastapi.testclient import TestClient

    assert north.post("/snapshots", json={}, headers={"x-csrf-token": "wrong"}).status_code == 403
    with TestClient(app) as anon:
        assert anon.get("/api/v1/series").status_code == 401


def test_future_cutoff_is_refused(north: Any) -> None:
    r = north.get("/series", params={"as_of": "2030-01-01T00:00:00Z"})
    assert r.status_code == 422 and r.json()["error"]["code"] == "future_cutoff"


def test_misspelt_field_is_refused_instead_of_ignored(north: Any) -> None:
    r = north.post("/snapshots", json={"cutoff": "2026-01-06T10:00:00Z"})
    assert r.status_code == 422 and "cutoff" in r.json()["error"]["field_errors"]


def _submit(api: Any, key: str, **body: Any) -> Any:
    return api.post("/forecasts", headers={"idempotency-key": key}, json=body)


def test_t13_idempotent_submission(north: Any) -> None:
    snap = north.post("/snapshots", json={}).json()
    sid = _series(north, "hotel-02")["id"]
    body = {
        "snapshot_id": snap["id"],
        "series_ids": [sid],
        "horizon_days": 3,
        "backtest_origins": 1,
    }
    key = f"idem-{uuid.uuid4()}"
    results: list[Any] = []
    threads = [
        threading.Thread(target=lambda: results.append(_submit(north, key, **body)))
        for _ in range(2)
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sorted(r.status_code for r in results) == [200, 202]
    assert len({r.json()["id"] for r in results}) == 1
    assert _submit(north, key, **(body | {"horizon_days": 4})).status_code == 409


def test_cancel_queued_run(north: Any) -> None:
    from chronos_x.worker.main import execute

    snap = north.post("/snapshots", json={}).json()
    run = _submit(
        north, f"c-{uuid.uuid4()}", snapshot_id=snap["id"], horizon_days=2, backtest_origins=0
    ).json()
    assert north.post(f"/runs/{run['id']}/cancel").json()["state"] == "CANCELLED"
    while execute("test-worker"):  # drain the queue; the cancelled run must never be claimed
        pass
    after = north.get(f"/runs/{run['id']}").json()
    assert after["state"] == "CANCELLED" and after["attempts"] == 0

"""Exports, audit, member permissions, limits and queue control."""

import uuid
from typing import Any

import pytest

from tests.conftest import finished, submit

pytestmark = pytest.mark.postgres


@pytest.fixture(scope="module")
def admin(login: Any, north: Any) -> Any:
    return login("admin@northwind.demo")


def member(admin: Any, email: str) -> str:
    return next(m["id"] for m in admin.get("/members").json() if m["email"] == email)


def test_export_rechecks_permission_when_downloading(admin: Any, north: Any, login: Any) -> None:
    run = finished(north, submit(north))
    e = north.post("/exports", json={"run_id": run["id"]}).json()
    path = e["download_url"].removeprefix("/api/v1")
    r = north.get(path)
    assert r.status_code == 200 and r.text.startswith("series,unit,model")
    assert admin.get(path).status_code in (403, 404)  # someone else's export
    mid = member(admin, "analyst@northwind.demo")
    assert admin.patch(f"/members/{mid}", json={"revoked": ["export"]}).status_code == 200
    assert north.get(path).status_code == 403
    assert admin.patch(f"/members/{mid}", json={"revoked": []}).status_code == 200
    assert north.get(path).status_code == 200


def test_export_cells_cannot_become_formulas() -> None:
    from chronos_x.api.routes.admin import safe_cell

    assert [safe_cell(v) for v in ("=1+1", "+x", "-x", "@x", "\tx", "hotel", -3.5)] == [
        "'=1+1", "'+x", "'-x", "'@x", "'\tx", "hotel", -3.5]  # fmt: skip


def test_audit_is_scoped_and_restricted(admin: Any, north: Any, harbor: Any, login: Any) -> None:
    assert north.get("/audit").status_code == 403
    auditor = login("auditor@northwind.demo")
    page = auditor.get("/audit", params={"limit_": 5}).json()
    assert len(page["items"]) == 5 and page["next_cursor"]
    older = auditor.get("/audit", params={"limit_": 5, "before": page["next_cursor"]}).json()
    assert older["items"][0]["id"] < page["items"][-1]["id"]
    assert all("Harbor" not in (i["actor"] or "") for i in page["items"] + older["items"])
    assert auditor.post("/snapshots", json={}).status_code == 403


def test_role_change_ends_sessions_and_self_change_is_refused(admin: Any, login: Any) -> None:
    viewer = login("viewer@northwind.demo")
    mid = member(admin, "viewer@northwind.demo")
    assert viewer.get("/series").status_code == 200
    assert admin.patch(f"/members/{mid}", json={"role": "analyst"}).status_code == 200
    assert viewer.get("/series").status_code == 401
    assert admin.patch(f"/members/{mid}", json={"role": "viewer"}).status_code == 200
    own = member(admin, "admin@northwind.demo")
    assert admin.patch(f"/members/{own}", json={"role": "auditor"}).status_code == 403
    assert admin.patch(f"/members/{uuid.uuid4()}", json={"role": "viewer"}).status_code == 404


def test_queue_limit_returns_429_and_horizon_limit_422(admin: Any, north: Any) -> None:
    assert north.put("/settings/limits", json={"active_jobs": 1}).status_code == 403
    assert admin.put("/settings/limits", json={"active_jobs": 0}).status_code == 422
    assert admin.put("/settings/limits", json={"active_jobs": 1, "max_horizon_days": 14}).status_code == 200  # fmt: skip
    run = submit(north)
    snap = run["params"]["snapshot_id"]
    r = north.post("/forecasts", headers={"idempotency-key": f"q-{uuid.uuid4()}"}, json={"snapshot_id": snap})  # fmt: skip
    assert r.status_code == 429 and r.headers["retry-after"]
    assert north.post(f"/runs/{run['id']}/cancel").status_code in (200, 202)
    long = {"snapshot_id": snap, "horizon_days": 28}
    r = north.post("/forecasts", headers={"idempotency-key": f"q-{uuid.uuid4()}"}, json=long)
    assert r.status_code == 422 and "horizon_days" in r.json()["error"]["field_errors"]
    admin.put("/settings/limits", json={"active_jobs": 8, "max_horizon_days": 90})


def test_rate_limiter_blocks_then_names_the_wait() -> None:
    from chronos_x.core.config import RateLimiter
    from chronos_x.core.errors import ApiError

    lim = RateLimiter()
    for _ in range(3):
        lim.check("a", 3)
    lim.check("b", 3)
    with pytest.raises(ApiError) as e:
        lim.check("a", 3)
    assert e.value.status == 429 and e.value.headers and int(e.value.headers["retry-after"]) >= 1

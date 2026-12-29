"""Session cookies, rotation, expiry, logout and the recent-identity check, against stored rows."""

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, update

from chronos_x.auth.sessions import token_hash
from chronos_x.core.settings import Settings
from chronos_x.db.models import AuditEvent
from chronos_x.db.models import Session as DbSession
from chronos_x.db.session import owner_transaction
from tests.conftest import finished, submit

pytestmark = pytest.mark.postgres


def _token(api: Any) -> str:
    return api.c.cookies["chronos_session"]


def _age(api: Any, **values: Any) -> None:
    with owner_transaction() as s:
        s.execute(update(DbSession).where(DbSession.id == token_hash(_token(api))).values(**values))


def test_cookie_flags_and_stored_hash(app: Any, seeded: Any) -> None:
    who = "viewer@northwind.demo"
    r = TestClient(app).post("/api/v1/sessions", json={"email": who, "password": seeded[who]["password"]})  # fmt: skip
    flags = r.headers["set-cookie"].lower()
    assert "httponly" in flags and "samesite=strict" in flags
    token = r.cookies["chronos_session"]
    assert token not in r.text
    with owner_transaction() as s:
        ids = set(s.scalars(select(DbSession.id)))
    assert token_hash(token) in ids and token not in ids


def test_every_sign_in_gets_a_new_token_and_logout_ends_it(login: Any) -> None:
    a, b = login("viewer@northwind.demo"), login("viewer@northwind.demo")
    assert _token(a) != _token(b)
    stolen = _token(a)
    assert a.post("/sessions/logout").status_code in (200, 204)
    a.c.cookies.set("chronos_session", stolen)
    assert a.get("/me").status_code == 401
    assert b.get("/me").status_code == 200


def test_idle_and_absolute_expiry(login: Any) -> None:
    idle, old = login("viewer@northwind.demo"), login("viewer@northwind.demo")
    _age(idle, last_seen_at=datetime.now(UTC) - timedelta(minutes=31))
    _age(old, expires_at=datetime.now(UTC) - timedelta(seconds=1))
    assert idle.get("/me").status_code == 401
    assert old.get("/me").status_code == 401


def test_sensitive_actions_need_a_recent_identity_check(
    north: Any, login: Any, seeded: Any
) -> None:
    who = "analyst@northwind.demo"
    run = finished(north, submit(north, models=["seasonal_naive"]))
    api = login(who)
    body = {"run_id": run["id"], "kind": "metrics"}
    assert api.post("/exports", json=body).status_code == 201
    _age(api, confirmed_at=datetime.now(UTC) - timedelta(minutes=16))
    refused = api.post("/exports", json=body)
    assert refused.status_code == 403 and refused.json()["error"]["code"] == "step_up_required"
    assert api.get("/me").status_code == 200  # ordinary reading goes on
    assert api.post("/sessions/confirm", json={"password": "wrong"}).status_code == 403
    assert api.post("/exports", json=body).status_code == 403
    assert (
        api.post("/sessions/confirm", json={"password": seeded[who]["password"]}).status_code == 204
    )
    assert api.post("/exports", json=body).status_code == 201
    with owner_transaction() as s:
        seen = s.scalars(
            select(AuditEvent.outcome).where(AuditEvent.action == "identity_confirm")
        ).all()
    assert sorted(seen) == ["denied", "success"]


def test_admin_changes_need_it_too(login: Any) -> None:
    admin = login("admin@northwind.demo")
    target = next(m for m in admin.get("/members").json() if m["role"] == "viewer")
    _age(admin, confirmed_at=datetime.now(UTC) - timedelta(hours=1))
    r = admin.patch(f"/members/{target['id']}", json={"revoked": []})
    assert r.json()["error"]["code"] == "step_up_required"


def test_production_refuses_demo_sign_in() -> None:
    with pytest.raises(ValueError, match="demo authentication"):
        Settings(env="production", demo_auth=True)

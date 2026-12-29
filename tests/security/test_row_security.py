"""Row policies exercised directly on PostgreSQL with the runtime roles, without application filters."""

from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.exc import ProgrammingError

pytestmark = pytest.mark.postgres


def _tenants() -> dict[str, Any]:
    from chronos_x.db.session import owner_transaction

    with owner_transaction() as s:
        return {slug: i for i, slug in s.execute(text("SELECT id, slug FROM tenants"))}


def test_runtime_roles_cannot_bypass_row_security(north: Any) -> None:
    from chronos_x.db.session import owner_transaction

    with owner_transaction() as s:
        roles = s.execute(text("SELECT rolname, rolsuper, rolbypassrls, rolcreaterole FROM pg_roles "
                               "WHERE rolname IN ('chronos_app', 'chronos_worker')")).all()  # fmt: skip
        assert len(roles) == 2 and not any(r[1] or r[2] or r[3] for r in roles)
        unprotected = s.scalars(text(
            "SELECT c.relname FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
            "WHERE n.nspname = 'public' AND c.relkind = 'r' AND c.relname <> 'alembic_version' "
            "AND NOT (c.relrowsecurity AND c.relforcerowsecurity)")).all()  # fmt: skip
        assert unprotected == []


@pytest.mark.parametrize("role", ["app", "worker"])
def test_no_context_reads_nothing_and_context_reads_one_tenant(
    north: Any, harbor: Any, role: str
) -> None:
    from chronos_x.db.session import transaction

    ids = _tenants()
    with transaction(role=role) as s:
        assert s.scalar(text("SELECT count(*) FROM observations")) == 0
    for slug in ("northwind", "harbor", "northwind"):  # pooled connections are reused in turn
        with transaction(ids[slug], role=role) as s:
            seen = s.scalars(text("SELECT DISTINCT tenant_id FROM observations")).all()
            assert seen == [ids[slug]]
    with transaction(role=role) as s:  # the setting ended with its transaction
        assert s.scalar(text("SELECT count(*) FROM series")) == 0


def test_writes_for_another_tenant_are_rejected(north: Any, harbor: Any) -> None:
    from chronos_x.db.session import transaction

    ids = _tenants()
    with pytest.raises(ProgrammingError, match="row-level security"), transaction(ids["harbor"]) as s:  # fmt: skip
        s.execute(text("INSERT INTO series (id, tenant_id, key, unit, timezone) VALUES "
                       "(gen_random_uuid(), :t, 'x', 'portions', 'UTC')"), {"t": ids["northwind"]})  # fmt: skip
    with transaction(ids["harbor"]) as s:
        moved = s.execute(text("UPDATE series SET unit = 'kg' WHERE tenant_id = :t"), {"t": ids["northwind"]})  # fmt: skip
        assert moved.rowcount == 0  # type: ignore[attr-defined]


@pytest.mark.parametrize(
    ("role", "sql"),
    [
        ("app", "UPDATE audit_events SET action = 'x'"),
        ("app", "DELETE FROM audit_events"),
        ("app", "UPDATE observations SET value = 0"),
        ("app", "DELETE FROM snapshot_rows"),
        ("app", "SELECT password_hash FROM identities"),
        ("app", "INSERT INTO forecasts (tenant_id) VALUES (gen_random_uuid())"),
        ("worker", "SELECT * FROM sessions"),
        ("worker", "SELECT * FROM memberships"),
        ("worker", "UPDATE model_aliases SET alias = 'x'"),
        ("worker", "INSERT INTO approvals (id) VALUES (gen_random_uuid())"),
        ("worker", "SELECT auth_identity('analyst@northwind.demo')"),
        ("app", "CREATE TABLE evil (id int)"),
    ],
)
def test_least_privilege(north: Any, role: str, sql: str) -> None:
    from chronos_x.db.session import transaction

    with pytest.raises(ProgrammingError, match="permission denied"), transaction(_tenants()["northwind"], role=role) as s:  # fmt: skip
        s.execute(text(sql))


def test_worker_queue_policy_applies_only_without_a_tenant(north: Any, harbor: Any) -> None:
    """The cross-tenant view needed to claim jobs disappears once a job's tenant is set."""
    from chronos_x.db.session import transaction

    snap = north.post("/snapshots", json={}).json()
    r = north.post("/forecasts", headers={"idempotency-key": "rls-queue-1"},
                   json={"snapshot_id": snap["id"], "backtest_origins": 0, "horizon_days": 1})  # fmt: skip
    ids = _tenants()
    q = text("SELECT count(*) FROM runs WHERE id = :i")
    with transaction(role="worker") as s:
        assert s.scalar(q, {"i": r.json()["id"]}) == 1
    with transaction(ids["harbor"], role="worker") as s:
        assert s.scalar(q, {"i": r.json()["id"]}) == 0
    north.post(f"/runs/{r.json()['id']}/cancel")


def test_failed_sign_in_is_recorded_but_visible_to_no_tenant(app: Any, seeded: Any) -> None:
    from fastapi.testclient import TestClient

    from chronos_x.db.session import owner_transaction, transaction

    with TestClient(app) as c:
        assert (
            c.post("/api/v1/sessions", json={"email": "x@y.z", "password": "no"}).status_code == 401
        )
    q = text("SELECT count(*) FROM audit_events WHERE tenant_id IS NULL AND action = 'sign_in'")
    with owner_transaction() as s:
        assert (s.scalar(q) or 0) >= 1
    with transaction(_tenants()["harbor"]) as s:
        assert s.scalar(q) == 0

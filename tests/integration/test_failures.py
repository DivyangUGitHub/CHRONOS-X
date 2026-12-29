"""Controlled failure drills: full disk, unreachable database, retention and workspace deletion."""

import errno
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, func, select, text
from sqlalchemy.exc import OperationalError

from chronos_x import ops
from chronos_x.db import session as db_session
from chronos_x.db.models import Import, Observation, Tenant
from chronos_x.db.session import owner_transaction
from chronos_x.worker import main as worker
from tests.conftest import DATA_DIR

pytestmark = pytest.mark.postgres
ROW = (b"event_id,series_id,period,event_at,available_at,revision,target,unit,censored,source\n"
       b"%s,%s,2025-04-01,2025-04-01T10:30:00Z,2025-04-02T06:00:00Z,1,5,portions,false,t\n")  # fmt: skip


def _upload(api: Any, event: bytes) -> Any:
    return api.post("/imports", files={"file": ("drill.csv", ROW % (event, event), "text/csv")})


def _imports() -> int:
    with owner_transaction() as s:
        return s.scalar(select(func.count()).select_from(Import)) or 0


def test_full_disk_refuses_the_import_and_leaves_nothing_behind(
    north: Any, monkeypatch: Any
) -> None:
    before, files = _imports(), set((DATA_DIR / "raw").rglob("*.bin"))
    real = Path.write_bytes

    def full(self: Path, data: bytes) -> int:
        real(self, data[:10])  # a full disk often leaves a truncated file
        raise OSError(errno.ENOSPC, "No space left on device")

    monkeypatch.setattr(Path, "write_bytes", full)
    r = _upload(north, b"disk-1")
    error = r.json()["error"]
    assert (r.status_code, error["code"], error["retryable"]) == (503, "storage_unavailable", True)
    monkeypatch.undo()
    assert _imports() == before and set((DATA_DIR / "raw").rglob("*.bin")) == files
    assert _upload(north, b"disk-1").status_code == 201


def _unreachable(monkeypatch: Any) -> None:
    dead = create_engine("postgresql+psycopg://nobody@127.0.0.1:1/none", connect_args={"connect_timeout": 2})  # fmt: skip
    from sqlalchemy.orm import sessionmaker

    monkeypatch.setattr(db_session, "_factory", lambda role: sessionmaker(dead))
    monkeypatch.setattr("chronos_x.api.main.engine", lambda: dead)


def test_unreachable_database_is_a_clear_retryable_answer(
    app: Any, north: Any, monkeypatch: Any
) -> None:
    _unreachable(monkeypatch)
    assert TestClient(app).get("/ready").status_code == 503
    assert TestClient(app).get("/health").status_code == 200
    r = north.get("/series")
    assert r.status_code == 503 and r.json()["error"]["retryable"] is True
    assert "127.0.0.1" not in r.text and "nobody" not in r.text
    monkeypatch.undo()
    assert north.get("/series").status_code == 200


def test_worker_waits_out_a_database_outage(north: Any, monkeypatch: Any) -> None:
    calls: list[str] = []

    class Stop(Exception):
        pass

    def claim(_: str, __: int | None = None) -> bool:
        calls.append("claim")
        if len(calls) == 1:
            raise OperationalError("SELECT", {}, Exception("connection refused"))
        raise Stop

    monkeypatch.setattr(worker, "execute", claim)
    monkeypatch.setattr(worker.time, "sleep", lambda _: calls.append("wait"))
    with pytest.raises(Stop):
        worker.main()
    assert calls == ["claim", "wait", "claim"]


def test_retention_removes_raw_bytes_but_keeps_the_ledger(north: Any) -> None:
    imp = _upload(north, b"retention-1").json()
    with owner_transaction() as s:
        row = s.get(Import, uuid.UUID(imp["id"]))
        assert row
        row.created_at = datetime.now(UTC) - timedelta(days=366)
        path = DATA_DIR / "raw" / row.raw_key
    assert path.is_file()
    assert ops.apply_retention()["northwind"]["raw_files"] == 1
    assert not path.exists()
    assert ops.apply_retention()["northwind"]["raw_files"] == 0
    with owner_transaction() as s:
        assert s.scalar(select(func.count()).select_from(Observation).where(Observation.import_id == uuid.UUID(imp["id"])))  # fmt: skip
        row = s.get(Import, uuid.UUID(imp["id"]))
        assert row and row.sha256 == imp["sha256"] and row.raw_deleted_at


def test_deleting_a_workspace_erases_it_and_spares_the_other(north: Any, harbor: Any) -> None:
    with owner_transaction() as s:
        ids = dict(s.execute(select(Tenant.slug, Tenant.id)).tuples().all())
        kept = s.scalar(select(func.count()).select_from(Observation).where(Observation.tenant_id == ids["northwind"]))  # fmt: skip
    assert ops.delete_workspace("harbor")["observations"] > 0
    assert harbor.get("/me").status_code == 401
    assert not (DATA_DIR / "raw" / str(ids["harbor"])).exists()
    with owner_transaction() as s:
        scoped = "SELECT table_name FROM information_schema.columns WHERE table_schema = 'public' AND column_name = 'tenant_id'"  # fmt: skip
        for table in s.scalars(text(scoped)).all():
            q = f"SELECT count(*) FROM {table} WHERE tenant_id = :t"  # noqa: S608 - catalog names
            assert s.scalar(text(q), {"t": ids["harbor"]}) == 0, table
        assert s.scalar(text("SELECT count(*) FROM identities WHERE email LIKE '%harbor%'")) == 0
        assert s.scalar(select(func.count()).select_from(Observation).where(Observation.tenant_id == ids["northwind"])) == kept  # fmt: skip
    assert north.get("/me").status_code == 200

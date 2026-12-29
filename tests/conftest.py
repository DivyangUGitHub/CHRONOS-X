"""Integration fixtures: every test file gets a fresh copy of a seeded chronos_test database.

The demo database is never touched. Requires `docker compose up -d postgres` and .env.
"""

import json
import os
import tempfile
import uuid
from collections.abc import Iterator
from pathlib import Path
from typing import Any

# Before NumPy loads: test processes run side by side, so each keeps to one BLAS/OpenMP thread.
for _var in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS"):
    os.environ.setdefault(_var, "1")

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

from chronos_x.core.settings import Settings

# One database per pytest-xdist process, so files can run side by side.
TEST_DB = f"chronos_test_{os.environ.get('PYTEST_XDIST_WORKER', 'main')}"
_settings = Settings()
_base = make_url(_settings.database_url)


def _test_url(url: str) -> str:
    return make_url(url).set(database=TEST_DB).render_as_string(hide_password=False)


DATA_DIR = Path(tempfile.mkdtemp(prefix="chronos-it-"))
os.environ |= {"CHRONOS_DATABASE_URL": _test_url(_settings.database_url),
               "CHRONOS_APP_DATABASE_URL": _test_url(_settings.url_for("app")),
               "CHRONOS_WORKER_DATABASE_URL": _test_url(_settings.url_for("worker")), "CHRONOS_DATA_DIR": str(DATA_DIR),
               "CHRONOS_LEASE_SECONDS": "3"}  # fmt: skip


def _admin(*statements: str) -> None:
    admin = create_engine(_base.set(database="postgres"), isolation_level="AUTOCOMMIT")
    try:
        with admin.connect() as c:
            for sql in statements:
                c.execute(text(sql))
    finally:
        admin.dispose()


def _fresh(template: str) -> tuple[str, str]:
    return (f"DROP DATABASE IF EXISTS {TEST_DB} WITH (FORCE)",
            f"CREATE DATABASE {TEST_DB} TEMPLATE {template}")  # fmt: skip


@pytest.fixture(scope="session")
def _template() -> Iterator[str]:
    """Migrate and seed once; each file then copies the result, so files cannot affect each other."""
    name = f"{TEST_DB}_seeded"
    try:
        _admin(*_fresh("template1"))
    except Exception as e:  # noqa: BLE001
        pytest.skip(f"PostgreSQL unavailable: {e}")
    from alembic import command
    from alembic.config import Config

    root = Path(__file__).resolve().parents[1]
    cfg = Config(str(root / "alembic.ini"))
    cfg.set_main_option("script_location", str(root / "migrations"))
    command.upgrade(cfg, "head")
    from chronos_x.cli import seed

    seed("smoke", 42, reset=False)
    _admin(f"DROP DATABASE IF EXISTS {name} WITH (FORCE)",
           f"SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = '{TEST_DB}'",  # noqa: S608 - our own constant
           f"ALTER DATABASE {TEST_DB} RENAME TO {name}")  # fmt: skip
    yield name
    _admin(*(f"DROP DATABASE IF EXISTS {n} WITH (FORCE)" for n in (TEST_DB, name)))


@pytest.fixture(scope="module")
def seeded(_template: str) -> dict[str, Any]:
    _admin(*_fresh(_template))
    return json.loads((DATA_DIR / "demo_credentials.json").read_text())


class Api:
    def __init__(self, client: Any, csrf: str) -> None:
        self.c, self.csrf = client, csrf

    def __getattr__(self, method: str) -> Any:
        def call(path: str, **kw: Any) -> Any:
            headers = {"x-csrf-token": self.csrf} | kw.pop("headers", {})
            return self.c.request(method.upper(), f"/api/v1{path}", headers=headers, **kw)

        return call


@pytest.fixture(scope="module")
def app(seeded: dict[str, Any]) -> Any:
    from chronos_x.api.main import create_app

    return create_app()


@pytest.fixture(scope="module")
def login(app: Any, seeded: dict[str, Any]) -> Iterator[Any]:
    from fastapi.testclient import TestClient

    clients: list[TestClient] = []

    def _login(email: str, fresh_app: bool = False) -> Api:
        from chronos_x.api.main import create_app

        c = TestClient(create_app() if fresh_app else app)  # fresh_app simulates an API restart
        clients.append(c)
        r = c.post("/api/v1/sessions", json={"email": email, "password": seeded[email]["password"]})
        assert r.status_code == 200, r.text
        return Api(c, r.json()["csrf_token"])

    yield _login
    for c in clients:
        c.close()


@pytest.fixture(scope="module")
def north(login: Any) -> Api:
    api = login("analyst@northwind.demo")
    assert api.post("/imports/sample").status_code == 201
    return api


@pytest.fixture(scope="module")
def harbor(login: Any) -> Api:
    api = login("analyst@harbor.demo")
    assert api.post("/imports/sample").status_code == 201
    return api


def submit(api: Any, series_key: str = "hotel-02", **extra: Any) -> dict[str, Any]:
    """Queue a small forecast job for one series."""
    snap = api.post("/snapshots", json={}).json()
    sid = next(x["id"] for x in api.get("/series").json()["items"] if x["key"] == series_key)
    body = {"snapshot_id": snap["id"], "series_ids": [sid], "horizon_days": 3,
            "backtest_origins": 1} | extra  # fmt: skip
    r = api.post("/forecasts", headers={"idempotency-key": f"t-{uuid.uuid4()}"}, json=body)
    assert r.status_code == 202, r.text
    return r.json()


def drain() -> None:
    from chronos_x.worker.main import execute, recover_expired

    recover_expired()
    while execute("test"):
        pass


def finished(api: Any, run: dict[str, Any]) -> dict[str, Any]:
    drain()
    done = api.get(f"/runs/{run['id']}").json()
    assert done["state"] == "SUCCEEDED", done["error"]
    return done

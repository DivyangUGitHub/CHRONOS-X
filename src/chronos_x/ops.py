"""Backup and the restore drill. Both run PostgreSQL client tools inside the project's own container."""

import hashlib
import json
import shlex
import shutil
import subprocess
import tarfile
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import numpy as np
from sqlalchemy import Engine, create_engine, delete, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

from chronos_x.core.config import limit
from chronos_x.core.settings import ROOT, get_settings
from chronos_x.db.models import (
    AuditEvent,
    ExportRequest,
    Forecast,
    Identity,
    Import,
    Membership,
    Run,
    Tenant,
)
from chronos_x.db.models import Session as DbSession
from chronos_x.db.session import owner_transaction
from chronos_x.observability import checkpoints
from chronos_x.observability.audit import audit

RESTORE_DB = "chronos_restore_drill"


def _pg(tool: str, *args: str, **kw: Any) -> None:
    owner = make_url(get_settings().database_url).username or ""
    cmd = [*shlex.split(get_settings().pg_exec), tool, "-U", owner, *args]
    r = subprocess.run(cmd, cwd=ROOT, stderr=subprocess.PIPE, **kw)  # noqa: S603 - fixed tools, no shell
    if r.returncode:
        raise SystemExit(f"{tool} failed: {r.stderr.decode(errors='replace')[-800:]}")


def _engine(database: str | None = None) -> Engine:
    url = make_url(get_settings().database_url)
    return create_engine(url.set(database=database) if database else url)


def security_state(e: Engine) -> dict[str, Any]:
    """Everything a restore must preserve for tenant isolation and revocation."""
    q = {
        "policies": "SELECT tablename, policyname, roles::text, cmd, qual, with_check FROM pg_policies WHERE schemaname='public'",
        "forced": "SELECT relname FROM pg_class WHERE relnamespace='public'::regnamespace AND relrowsecurity AND relforcerowsecurity",
        "grants": "SELECT table_name, grantee, privilege_type FROM information_schema.role_table_grants "
                  "WHERE table_schema='public' AND grantee IN ('chronos_app','chronos_worker')",
        "memberships": "SELECT tenant_id::text, identity_id::text, role, revoked::text FROM memberships",
        "revoked_sessions": "SELECT id, revoked_at::text FROM sessions WHERE revoked_at IS NOT NULL",
        "schema": "SELECT version_num FROM alembic_version",
    }  # fmt: skip
    with e.connect() as c:
        return {k: sorted(tuple(map(str, r)) for r in c.execute(text(v))) for k, v in q.items()}


def _counts(e: Engine) -> dict[str, int]:
    with e.connect() as c:
        tables = c.scalars(text("SELECT tablename FROM pg_tables WHERE schemaname='public' ORDER BY 1"))  # fmt: skip
        return {t: c.scalar(text(f'SELECT count(*) FROM "{t}"')) or 0 for t in tables.all()}  # noqa: S608


def _sha(p: Path) -> str:
    with p.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def backup(out: Path | None = None) -> Path:
    data = get_settings().data_dir
    out = out or data / "backups" / f"{datetime.now(UTC):%Y%m%dT%H%M%SZ}"
    out.mkdir(parents=True)
    e = _engine()
    try:
        with Session(e) as s:
            checkpoints.write(s)
        counts, security = _counts(e), security_state(e)
        with (out / "database.dump").open("wb") as f:
            _pg("pg_dump", "-Fc", str(e.url.database), stdout=f)
    finally:
        e.dispose()
    with tarfile.open(out / "files.tar", "w") as tar:  # the signing key is deliberately left out
        for name in ("artifacts", "checkpoints"):
            if (data / name).is_dir():
                tar.add(data / name, arcname=name)
    files = {p.name: _sha(p) for p in sorted(out.iterdir())}
    (out / "manifest.json").write_text(json.dumps(
        {"created_at": datetime.now(UTC).isoformat(), "files": files, "counts": counts,
         "security_sha256": hashlib.sha256(json.dumps(security).encode()).hexdigest()}, indent=1))  # fmt: skip
    return out


def reproduce(s: Session, run: Run) -> dict[str, Any]:
    """Run a stored forecast again from its frozen snapshot and compare every quantile."""
    from chronos_x.features.lags import FEATURE_VERSION
    from chronos_x.worker.dispatch import forecast_job

    recorded = (run.result or {}).get("feature_version")
    out = forecast_job(s, run.id, run.tenant_id, run.params, lambda _: None, lambda: None)
    key = lambda f: (str(f.series_id), f.model, f.target_date, f.quantile)  # noqa: E731
    new = {key(f): f.value for f in out.rows if isinstance(f, Forecast)}
    old = {key(f): f.value for f in s.scalars(select(Forecast).where(Forecast.run_id == run.id))}
    gap = max((abs(new[k] - old[k]) for k in old.keys() & new.keys()), default=float("nan"))
    problems = []
    if recorded != FEATURE_VERSION:  # reported even when the rounded numbers agree
        problems.append(f"feature version changed: run used {recorded}, runtime has {FEATURE_VERSION}")  # fmt: skip
    if (run.result or {}).get("snapshot_digest") != out.result["snapshot_digest"]:
        problems.append("snapshot digest changed")
    if old.keys() != new.keys():
        problems.append(f"{len(old.keys() ^ new.keys())} forecast keys differ")
    if not np.isfinite(gap) or gap > 1e-4:
        problems.append(f"largest difference {gap:.6g}")
    return {"run_id": str(run.id), "values": len(old), "max_difference": gap, "problems": problems}


def restore_test(source: Path, run_id: str | None = None) -> dict[str, Any]:
    """Restore into a disposable database, check isolation and reproduce one forecast. Never touches the
    live database; the disposable one is dropped afterwards."""
    manifest = json.loads((source / "manifest.json").read_text())
    for name, want in manifest["files"].items():
        if _sha(source / name) != want:
            raise SystemExit(f"{name} does not match the backup manifest")
    admin = _engine("postgres").execution_options(isolation_level="AUTOCOMMIT")
    target = _engine(RESTORE_DB)
    report: dict[str, Any] = {"backup": source.name, "problems": []}
    problems: list[str] = report["problems"]
    try:
        with admin.connect() as c:
            c.execute(text(f"DROP DATABASE IF EXISTS {RESTORE_DB} WITH (FORCE)"))
            c.execute(text(f"CREATE DATABASE {RESTORE_DB}"))
        with (source / "database.dump").open("rb") as f:
            _pg("pg_restore", "--exit-on-error", "-d", RESTORE_DB, stdin=f)
        got = _counts(target)
        problems += [f"{t}: {got.get(t)} rows, backup recorded {n}"
                     for t, n in manifest["counts"].items() if got.get(t, -1) < n]  # fmt: skip
        state = security_state(target)
        if hashlib.sha256(json.dumps(state).encode()).hexdigest() != manifest["security_sha256"]:
            problems.append("policies, grants, memberships or revocations differ from the source")
        report |= {"rows": sum(got.values()), "policies": len(state["policies"]),
                   "revoked_sessions": len(state["revoked_sessions"])}  # fmt: skip
        with target.connect() as c:  # default deny must survive the restore
            c.execute(text("SET ROLE chronos_app"))
            if visible := c.scalar(text("SELECT count(*) FROM observations")):
                problems.append(f"{visible} observations are visible without a tenant context")
        with Session(target) as s:
            q = select(Run).where(Run.kind == "forecast", Run.state == "SUCCEEDED")
            q = q.where(Run.id == run_id) if run_id else q.order_by(Run.created_at.desc())
            run = s.scalars(q.limit(1)).first()
            if run is None:
                report["forecast"] = "no succeeded forecast in this backup"
            else:
                report["forecast"] = reproduce(s, run)
                problems += report["forecast"]["problems"]
            s.rollback()
    finally:
        target.dispose()
        with admin.connect() as c:
            c.execute(text(f"DROP DATABASE IF EXISTS {RESTORE_DB} WITH (FORCE)"))
        admin.dispose()
    report["status"] = "FAILED" if problems else "PASSED"
    return report


def prune_backups(keep: int) -> list[str]:
    """Delete all but the newest `keep` backups; erased tenant data leaves backups only this way."""
    root = get_settings().data_dir / "backups"
    old = sorted(p for p in root.glob("*Z") if (p / "manifest.json").is_file())[: -max(keep, 1)]
    for p in old:
        shutil.rmtree(p)
    return [p.name for p in old]


def apply_retention(now: datetime | None = None) -> dict[str, dict[str, int]]:
    """Delete raw files, ended sessions and used exports past each workspace's retention period.

    Observations, runs and audit events stay: snapshots and forecasts must remain reproducible.
    Copies inside older backups disappear when those backups are pruned, not before.
    """
    now, out = now or datetime.now(UTC), {}
    with owner_transaction() as s:
        for t in s.scalars(select(Tenant)):
            before = now - timedelta(days=limit(t.limits, "retention_days"))
            old = s.scalars(select(Import).where(Import.tenant_id == t.id, Import.created_at < before,
                                                 Import.raw_deleted_at.is_(None))).all()  # fmt: skip
            for i in old:
                (get_settings().data_dir / "raw" / i.raw_key).unlink(missing_ok=True)
                i.raw_deleted_at = now
            ended = s.execute(delete(DbSession).where(DbSession.tenant_id == t.id, DbSession.expires_at < before))  # fmt: skip
            used = s.execute(delete(ExportRequest).where(ExportRequest.tenant_id == t.id, ExportRequest.expires_at < before))  # fmt: skip
            n = {"raw_files": len(old), "sessions": ended.rowcount, "exports": used.rowcount}  # type: ignore[attr-defined]
            if any(n.values()):
                audit(s, "retention", "success", tenant_id=t.id, **n)
            out[t.slug] = n
    return out


def delete_workspace(slug: str) -> dict[str, int]:
    """Erase one workspace: its rows in every table, its files, and identities it alone used."""
    from chronos_x.cli import DEMO_TABLES

    n: dict[str, int] = {}
    with owner_transaction() as s:
        t = s.scalar(select(Tenant).where(Tenant.slug == slug).with_for_update())
        if t is None:
            raise SystemExit(f"unknown workspace {slug!r}")
        tid = t.id
        people = list(s.scalars(select(Membership.identity_id).where(Membership.tenant_id == tid)))
        people += s.scalars(select(Identity.id).where(Identity.email == f"stream@{slug}.service"))
        for table in DEMO_TABLES:  # child tables first
            if table not in ("identities", "tenants"):
                r = s.execute(text(f"DELETE FROM {table} WHERE tenant_id = :t"), {"t": tid})  # noqa: S608 - constant names
                n[table] = r.rowcount  # type: ignore[attr-defined]
        shared = select(Membership.identity_id).union(select(AuditEvent.actor_id).where(AuditEvent.actor_id.is_not(None)))  # fmt: skip
        gone = s.execute(
            delete(Identity).where(Identity.id.in_(people), Identity.id.not_in(shared))
        )
        n["identities"] = gone.rowcount  # type: ignore[attr-defined]
        s.delete(t)
        audit(s, "workspace_deleted", "success", object_type="tenant", object_id=tid)
    data = get_settings().data_dir
    for kind in ("raw", "artifacts", "partitions"):
        shutil.rmtree(data / kind / str(tid), ignore_errors=True)
    return {k: v for k, v in n.items() if v}

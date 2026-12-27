"""Relational schema. Every tenant-scoped table carries tenant_id; composite foreign keys
(tenant_id, x_id) stop a row from referencing another tenant's object."""

import uuid
from datetime import date, datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Date,
    DateTime,
    Float,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

TS = DateTime(timezone=True)


class Base(DeclarativeBase):
    type_annotation_map = {dict[str, Any]: JSONB, list[Any]: JSONB}


def _id() -> Mapped[uuid.UUID]:
    return mapped_column(primary_key=True, default=uuid.uuid4)


def _created() -> Mapped[datetime]:
    return mapped_column(TS, server_default=func.now())


def _tenant_fk() -> Mapped[uuid.UUID]:
    return mapped_column(ForeignKey("tenants.id"), index=True)


class Tenant(Base):
    __tablename__ = "tenants"
    id: Mapped[uuid.UUID] = _id()
    slug: Mapped[str] = mapped_column(String(64), unique=True)
    name: Mapped[str] = mapped_column(String(200))
    # Simulated business date. Plans are made on the evening of sim_date for sim_date + 1.
    sim_date: Mapped[date | None] = mapped_column(Date)
    simulation: Mapped[bool] = mapped_column(default=True)
    # Per-tenant overrides of configs/limits.yaml, editable by the tenant administrator.
    limits: Mapped[dict[str, Any]] = mapped_column(default=dict, server_default="{}")
    created_at: Mapped[datetime] = _created()


class Identity(Base):
    __tablename__ = "identities"
    id: Mapped[uuid.UUID] = _id()
    email: Mapped[str] = mapped_column(String(254), unique=True)
    display_name: Mapped[str] = mapped_column(String(200))
    # Deferred: the API role has no SELECT grant on this column; see auth_identity() in migration 003.
    password_hash: Mapped[str] = mapped_column(Text, deferred=True)
    created_at: Mapped[datetime] = _created()


class Membership(Base):
    __tablename__ = "memberships"
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenants.id"), primary_key=True)
    identity_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("identities.id"), primary_key=True)
    role: Mapped[str] = mapped_column(String(32))
    # Permissions removed from the role default for this member (e.g. a revoked export right).
    revoked: Mapped[list[Any]] = mapped_column(default=list, server_default="[]")
    __table_args__ = (
        CheckConstraint(
            "role in ('viewer','analyst','ml_engineer','reviewer','tenant_admin','auditor')",
            name="ck_membership_role",
        ),
    )


class Session(Base):
    __tablename__ = "sessions"
    id: Mapped[str] = mapped_column(String(64), primary_key=True)  # sha256 of the cookie token
    identity_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("identities.id"), index=True)
    tenant_id: Mapped[uuid.UUID] = _tenant_fk()
    csrf_token: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = _created()
    last_seen_at: Mapped[datetime] = mapped_column(TS)
    expires_at: Mapped[datetime] = mapped_column(TS)
    revoked_at: Mapped[datetime | None] = mapped_column(TS)
    confirmed_at: Mapped[datetime] = (
        _created()
    )  # last proof of identity; sensitive actions need a recent one


class AuditEvent(Base):
    __tablename__ = "audit_events"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    tenant_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("tenants.id"), index=True)
    actor_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("identities.id"))
    action: Mapped[str] = mapped_column(String(64))
    object_type: Mapped[str | None] = mapped_column(String(64))
    object_id: Mapped[str | None] = mapped_column(String(64))
    outcome: Mapped[str] = mapped_column(String(16))
    detail: Mapped[dict[str, Any]] = mapped_column(default=dict)
    created_at: Mapped[datetime] = _created()
    # RETURNING would need read access, which tenantless rows (failed sign-ins) deliberately lack.
    __table_args__ = {"implicit_returning": False}


class Import(Base):
    __tablename__ = "imports"
    id: Mapped[uuid.UUID] = _id()
    tenant_id: Mapped[uuid.UUID] = _tenant_fk()
    filename: Mapped[str] = mapped_column(String(255))
    raw_key: Mapped[str] = mapped_column(String(128))
    sha256: Mapped[str] = mapped_column(String(64))
    size_bytes: Mapped[int] = mapped_column(BigInteger)
    kind: Mapped[str] = mapped_column(String(16), default="csv", server_default="csv")
    mode: Mapped[str] = mapped_column(String(16))  # retrospective | live
    # Receipt instant applied to every live row; NULL for retrospective imports.
    received_at: Mapped[datetime | None] = mapped_column(TS)
    status: Mapped[str] = mapped_column(String(16))  # accepted | partial | rejected
    rows_total: Mapped[int] = mapped_column(default=0)
    rows_accepted: Mapped[int] = mapped_column(default=0)
    rows_rejected: Mapped[int] = mapped_column(default=0)
    rows_duplicate: Mapped[int] = mapped_column(default=0)
    created_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("identities.id"))
    created_at: Mapped[datetime] = _created()
    raw_deleted_at: Mapped[datetime | None] = mapped_column(TS)  # retention removed the raw bytes
    # Contract column -> column in the file, as approved by the uploader. Replay needs it.
    mapping: Mapped[dict[str, Any] | None] = mapped_column()
    __table_args__ = (UniqueConstraint("tenant_id", "id"),)


class Series(Base):
    __tablename__ = "series"
    id: Mapped[uuid.UUID] = _id()
    tenant_id: Mapped[uuid.UUID] = _tenant_fk()
    key: Mapped[str] = mapped_column(String(128))
    unit: Mapped[str] = mapped_column(String(32))
    timezone: Mapped[str] = mapped_column(String(64), default="UTC")
    dimensions: Mapped[dict[str, Any]] = mapped_column(default=dict, server_default="{}")
    created_at: Mapped[datetime] = _created()
    __table_args__ = (UniqueConstraint("tenant_id", "key"), UniqueConstraint("tenant_id", "id"))


def _series_fk() -> ForeignKeyConstraint:
    return ForeignKeyConstraint(["tenant_id", "series_id"], ["series.tenant_id", "series.id"])


class Observation(Base):
    """Append-only revision ledger. A NULL value is a tombstone."""

    __tablename__ = "observations"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenants.id"))
    series_id: Mapped[uuid.UUID] = mapped_column()
    period: Mapped[date] = mapped_column(Date)
    revision: Mapped[int] = mapped_column(Integer)
    value: Mapped[float | None] = mapped_column(Float)
    censored: Mapped[bool] = mapped_column(default=False)
    event_id: Mapped[str] = mapped_column(String(128))
    source: Mapped[str] = mapped_column(String(64))
    event_at: Mapped[datetime] = mapped_column(TS)
    available_at: Mapped[datetime] = mapped_column(TS)
    received_at: Mapped[datetime] = mapped_column(TS)
    visible_at: Mapped[datetime] = mapped_column(TS)
    payload_digest: Mapped[str] = mapped_column(String(64))
    import_id: Mapped[uuid.UUID | None] = mapped_column()
    __table_args__ = (
        _series_fk(),
        ForeignKeyConstraint(["tenant_id", "import_id"], ["imports.tenant_id", "imports.id"]),
        UniqueConstraint("tenant_id", "series_id", "period", "revision"),
        UniqueConstraint("tenant_id", "source", "event_id"),
        CheckConstraint("revision >= 1", name="ck_obs_revision"),
        CheckConstraint("value is null or value >= 0", name="ck_obs_nonnegative"),
        Index("ix_obs_lookup", "tenant_id", "series_id", "period", "visible_at"),
    )


class Covariate(Base):
    """Known-future covariate vintages. Append-only; the latest vintage visible at an origin applies."""

    __tablename__ = "covariates"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    tenant_id: Mapped[uuid.UUID] = mapped_column()
    series_id: Mapped[uuid.UUID] = mapped_column()
    name: Mapped[str] = mapped_column(String(48))
    target_date: Mapped[date] = mapped_column(Date)
    value: Mapped[float] = mapped_column(Float)
    visible_at: Mapped[datetime] = mapped_column(TS)
    import_id: Mapped[uuid.UUID | None] = mapped_column()
    __table_args__ = (
        _series_fk(),
        ForeignKeyConstraint(["tenant_id", "import_id"], ["imports.tenant_id", "imports.id"]),
        UniqueConstraint("tenant_id", "series_id", "name", "target_date", "visible_at"),
    )


class StreamOffset(Base):
    """Next broker offset to read. Written in the same transaction as the events it covers."""

    __tablename__ = "stream_offsets"
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenants.id"), primary_key=True)
    topic: Mapped[str] = mapped_column(String(128), primary_key=True)
    partition: Mapped[int] = mapped_column(primary_key=True)
    next_offset: Mapped[int] = mapped_column(BigInteger)
    updated_at: Mapped[datetime] = mapped_column(TS, server_default=func.now())


class QualityIssue(Base):
    __tablename__ = "quality_issues"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    tenant_id: Mapped[uuid.UUID] = _tenant_fk()
    import_id: Mapped[uuid.UUID] = mapped_column()
    severity: Mapped[str] = mapped_column(String(16))  # error rows are quarantined
    code: Mapped[str] = mapped_column(String(48))
    message: Mapped[str] = mapped_column(Text)
    series_key: Mapped[str | None] = mapped_column(String(128))
    period: Mapped[date | None] = mapped_column(Date)
    row_number: Mapped[int | None] = mapped_column()
    raw: Mapped[dict[str, Any] | None] = mapped_column()
    __table_args__ = (
        ForeignKeyConstraint(["tenant_id", "import_id"], ["imports.tenant_id", "imports.id"]),
    )


class Snapshot(Base):
    __tablename__ = "snapshots"
    id: Mapped[uuid.UUID] = _id()
    tenant_id: Mapped[uuid.UUID] = _tenant_fk()
    cutoff: Mapped[datetime] = mapped_column(TS)
    digest: Mapped[str] = mapped_column(String(64))
    row_count: Mapped[int] = mapped_column()
    created_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("identities.id"))
    created_at: Mapped[datetime] = _created()
    __table_args__ = (UniqueConstraint("tenant_id", "id"),)


class SnapshotRow(Base):
    """Materialized membership, so a snapshot can never be rewritten by later imports."""

    __tablename__ = "snapshot_rows"
    snapshot_id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    observation_id: Mapped[int] = mapped_column(ForeignKey("observations.id"), primary_key=True)
    tenant_id: Mapped[uuid.UUID] = mapped_column()
    __table_args__ = (
        ForeignKeyConstraint(["tenant_id", "snapshot_id"], ["snapshots.tenant_id", "snapshots.id"]),
    )


class Run(Base):
    __tablename__ = "runs"
    id: Mapped[uuid.UUID] = _id()
    tenant_id: Mapped[uuid.UUID] = _tenant_fk()
    kind: Mapped[str] = mapped_column(String(32))
    state: Mapped[str] = mapped_column(String(16), default="QUEUED")
    params: Mapped[dict[str, Any]] = mapped_column()
    idempotency_key: Mapped[str] = mapped_column(String(128))
    request_digest: Mapped[str] = mapped_column(String(64))
    created_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("identities.id"))
    created_at: Mapped[datetime] = _created()
    started_at: Mapped[datetime | None] = mapped_column(TS)
    finished_at: Mapped[datetime | None] = mapped_column(TS)
    attempts: Mapped[int] = mapped_column(default=0)
    lease_owner: Mapped[str | None] = mapped_column(String(64))
    lease_expires_at: Mapped[datetime | None] = mapped_column(TS)
    fencing_token: Mapped[int] = mapped_column(default=0)
    cancel_requested: Mapped[bool] = mapped_column(default=False)
    error: Mapped[str | None] = mapped_column(Text)
    result: Mapped[dict[str, Any] | None] = mapped_column()
    __table_args__ = (
        UniqueConstraint("tenant_id", "idempotency_key"),
        UniqueConstraint("tenant_id", "id"),
        CheckConstraint(
            "state in ('QUEUED','RUNNING','SUCCEEDED','FAILED','CANCELLED','INTERRUPTED')",
            name="ck_run_state",
        ),
        Index("ix_runs_claim", "state", "lease_expires_at"),
        Index("ix_runs_list", "tenant_id", "created_at"),
    )


class RunEvent(Base):
    __tablename__ = "run_events"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    tenant_id: Mapped[uuid.UUID] = mapped_column()
    run_id: Mapped[uuid.UUID] = mapped_column()
    type: Mapped[str] = mapped_column(String(32))
    message: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = _created()
    __table_args__ = (
        ForeignKeyConstraint(["tenant_id", "run_id"], ["runs.tenant_id", "runs.id"]),
        Index("ix_run_events_run", "run_id", "id"),
    )


class Forecast(Base):
    __tablename__ = "forecasts"
    tenant_id: Mapped[uuid.UUID] = mapped_column()
    run_id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    series_id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    model: Mapped[str] = mapped_column(String(48), primary_key=True)
    target_date: Mapped[date] = mapped_column(Date, primary_key=True)
    quantile: Mapped[float] = mapped_column(Float, primary_key=True)
    lead: Mapped[int] = mapped_column()
    value: Mapped[float] = mapped_column(Float)
    __table_args__ = (
        ForeignKeyConstraint(["tenant_id", "run_id"], ["runs.tenant_id", "runs.id"]),
        _series_fk(),
    )


class RunMetric(Base):
    """Backtest metrics. series_id NULL = pooled across series; lead NULL = all leads."""

    __tablename__ = "run_metrics"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    tenant_id: Mapped[uuid.UUID] = mapped_column()
    run_id: Mapped[uuid.UUID] = mapped_column()
    series_id: Mapped[uuid.UUID | None] = mapped_column()
    model: Mapped[str] = mapped_column(String(48))
    lead: Mapped[int | None] = mapped_column()
    metric: Mapped[str] = mapped_column(String(32))
    value: Mapped[float | None] = mapped_column(Float)  # NULL = undefined (e.g. zero denominator)
    n: Mapped[int] = mapped_column()
    __table_args__ = (
        ForeignKeyConstraint(["tenant_id", "run_id"], ["runs.tenant_id", "runs.id"]),
        Index("ix_run_metrics_run", "run_id"),
    )


class SimTruth(Base):
    """Hidden latent demand. Only the ORACLE simulator reads this; never features or snapshots."""

    __tablename__ = "sim_truth"
    tenant_id: Mapped[uuid.UUID] = mapped_column()
    series_id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    period: Mapped[date] = mapped_column(Date, primary_key=True)
    latent_demand: Mapped[int] = mapped_column()
    __table_args__ = (_series_fk(),)


class Plan(Base):
    __tablename__ = "plans"
    id: Mapped[uuid.UUID] = _id()
    tenant_id: Mapped[uuid.UUID] = _tenant_fk()
    run_id: Mapped[uuid.UUID] = mapped_column()
    series_id: Mapped[uuid.UUID] = mapped_column()
    model: Mapped[str] = mapped_column(String(48))
    target_date: Mapped[date] = mapped_column(Date)
    shortage_cost: Mapped[int] = mapped_column()  # minor currency units per portion
    excess_cost: Mapped[int] = mapped_column()
    capacity: Mapped[int | None] = mapped_column()
    critical_ratio: Mapped[float] = mapped_column(Float)
    recommended_qty: Mapped[int] = mapped_column()
    chosen_qty: Mapped[int] = mapped_column()
    expected_loss: Mapped[float] = mapped_column(Float)
    explain: Mapped[dict[str, Any]] = mapped_column()
    created_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("identities.id"))
    created_at: Mapped[datetime] = _created()
    realized_demand: Mapped[int | None] = mapped_column()
    waste: Mapped[int | None] = mapped_column()
    shortage: Mapped[int | None] = mapped_column()
    realized_loss: Mapped[int | None] = mapped_column()
    realized_at: Mapped[datetime | None] = mapped_column(TS)
    __table_args__ = (
        ForeignKeyConstraint(["tenant_id", "run_id"], ["runs.tenant_id", "runs.id"]),
        _series_fk(),
        CheckConstraint("shortage_cost > 0 and excess_cost > 0", name="ck_plan_costs"),
        CheckConstraint("chosen_qty >= 0", name="ck_plan_qty"),
    )


def _run_fk() -> ForeignKeyConstraint:
    return ForeignKeyConstraint(["tenant_id", "run_id"], ["runs.tenant_id", "runs.id"])


class ModelVersion(Base):
    """A signed bundle: one fitted model per series plus calibration, for one tenant."""

    __tablename__ = "model_versions"
    id: Mapped[uuid.UUID] = _id()
    tenant_id: Mapped[uuid.UUID] = _tenant_fk()
    number: Mapped[int] = mapped_column()
    model: Mapped[str] = mapped_column(String(48))
    strategy: Mapped[str] = mapped_column(String(32), default="initial")
    state: Mapped[str] = mapped_column(String(16), default="CANDIDATE")
    artifact_key: Mapped[str] = mapped_column(String(160))
    artifact_digest: Mapped[str] = mapped_column(String(64))
    snapshot_id: Mapped[uuid.UUID] = mapped_column()
    run_id: Mapped[uuid.UUID] = mapped_column()
    trained_through: Mapped[date] = mapped_column(Date)
    evidence: Mapped[dict[str, Any] | None] = mapped_column()
    evidence_digest: Mapped[str | None] = mapped_column(String(64))
    mlflow_run_id: Mapped[str | None] = mapped_column(String(64))
    created_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("identities.id"))
    created_at: Mapped[datetime] = _created()
    __table_args__ = (
        UniqueConstraint("tenant_id", "number"),
        UniqueConstraint("tenant_id", "id"),
        ForeignKeyConstraint(["tenant_id", "snapshot_id"], ["snapshots.tenant_id", "snapshots.id"]),
        _run_fk(),
        CheckConstraint(
            "state in ('CANDIDATE','SHADOW','REVIEW','CHAMPION','REJECTED','ARCHIVED')",
            name="ck_model_version_state",
        ),
    )


def _version_fk(column: str = "version_id") -> ForeignKeyConstraint:
    return ForeignKeyConstraint(
        ["tenant_id", column], ["model_versions.tenant_id", "model_versions.id"]
    )


class ModelAlias(Base):
    __tablename__ = "model_aliases"
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenants.id"), primary_key=True)
    alias: Mapped[str] = mapped_column(String(32), primary_key=True)
    version_id: Mapped[uuid.UUID] = mapped_column()
    previous_id: Mapped[uuid.UUID | None] = mapped_column()
    updated_at: Mapped[datetime] = mapped_column(TS, server_default=func.now())
    __table_args__ = (_version_fk(), _version_fk("previous_id"))


class Approval(Base):
    """Binds one decision to the exact artifact and evidence digests that were reviewed."""

    __tablename__ = "approvals"
    id: Mapped[uuid.UUID] = _id()
    tenant_id: Mapped[uuid.UUID] = _tenant_fk()
    version_id: Mapped[uuid.UUID] = mapped_column()
    artifact_digest: Mapped[str] = mapped_column(String(64))
    evidence_digest: Mapped[str] = mapped_column(String(64))
    protocol_digest: Mapped[str] = mapped_column(String(64))
    requested_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("identities.id"))
    expires_at: Mapped[datetime] = mapped_column(TS)
    decision: Mapped[str] = mapped_column(String(16), default="PENDING")
    decided_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("identities.id"))
    decided_at: Mapped[datetime | None] = mapped_column(TS)
    reason: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = _created()
    __table_args__ = (
        _version_fk(),
        CheckConstraint(
            "decided_by is null or decided_by <> requested_by", name="ck_no_self_approval"
        ),
        CheckConstraint(
            "decision in ('PENDING','APPROVED','REJECTED','EXPIRED')", name="ck_approval_decision"
        ),
    )


class JanusState(Base):
    __tablename__ = "janus_state"
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenants.id"), primary_key=True)
    state: Mapped[str] = mapped_column(String(16), default="HEALTHY")
    paused_from: Mapped[str | None] = mapped_column(String(16))
    monitored_through: Mapped[date | None] = mapped_column(Date)
    cooldown_until: Mapped[date | None] = mapped_column(Date)
    retrains_used: Mapped[int] = mapped_column(default=0, server_default="0")
    updated_at: Mapped[datetime] = mapped_column(TS, server_default=func.now())


class JanusTransition(Base):
    __tablename__ = "janus_transitions"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    tenant_id: Mapped[uuid.UUID] = _tenant_fk()
    from_state: Mapped[str] = mapped_column(String(16))
    to_state: Mapped[str] = mapped_column(String(16))
    reason: Mapped[str] = mapped_column(Text)
    actor: Mapped[str] = mapped_column(String(64))  # role name, or "system"
    actor_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("identities.id"))
    created_at: Mapped[datetime] = _created()


class DriftEvent(Base):
    __tablename__ = "drift_events"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    tenant_id: Mapped[uuid.UUID] = mapped_column()
    version_id: Mapped[uuid.UUID] = mapped_column()
    series_id: Mapped[uuid.UUID | None] = mapped_column()
    detector: Mapped[str] = mapped_column(String(32))
    kind: Mapped[str] = mapped_column(String(24))  # residual | input | calibration | quality
    period: Mapped[date] = mapped_column(Date)
    statistic: Mapped[float] = mapped_column(Float)
    threshold: Mapped[float] = mapped_column(Float)
    detail: Mapped[dict[str, Any]] = mapped_column(default=dict)
    created_at: Mapped[datetime] = _created()
    __table_args__ = (
        _version_fk(),
        _series_fk(),
        # A re-run of the monitor cannot raise the same signal twice.
        UniqueConstraint("tenant_id", "version_id", "series_id", "detector", "period",
                         postgresql_nulls_not_distinct=True),
    )  # fmt: skip


class MetricWindow(Base):
    """Matured one-week windows of the champion's as-of forecasts."""

    __tablename__ = "metric_windows"
    tenant_id: Mapped[uuid.UUID] = mapped_column()
    version_id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    series_id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    week_ending: Mapped[date] = mapped_column(Date, primary_key=True)
    n: Mapped[int] = mapped_column()
    mae: Mapped[float | None] = mapped_column(Float)
    mase: Mapped[float | None] = mapped_column(Float)
    coverage_80: Mapped[float | None] = mapped_column(Float)
    missing: Mapped[int] = mapped_column()
    __table_args__ = (_version_fk(), _series_fk())


class Scenario(Base):
    __tablename__ = "scenarios"
    id: Mapped[uuid.UUID] = _id()
    tenant_id: Mapped[uuid.UUID] = _tenant_fk()
    run_id: Mapped[uuid.UUID] = mapped_column()
    request: Mapped[dict[str, Any]] = mapped_column()
    result: Mapped[dict[str, Any]] = mapped_column()
    created_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("identities.id"))
    created_at: Mapped[datetime] = _created()
    __table_args__ = (_run_fk(),)


class ExportRequest(Base):
    __tablename__ = "export_requests"
    id: Mapped[uuid.UUID] = _id()
    tenant_id: Mapped[uuid.UUID] = _tenant_fk()
    kind: Mapped[str] = mapped_column(String(24))
    run_id: Mapped[uuid.UUID] = mapped_column()
    created_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("identities.id"))
    expires_at: Mapped[datetime] = mapped_column(TS)
    created_at: Mapped[datetime] = _created()
    __table_args__ = (_run_fk(),)

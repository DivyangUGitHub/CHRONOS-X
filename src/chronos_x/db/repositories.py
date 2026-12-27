"""Tenant-scoped data access. Every function takes tenant_id from the authenticated principal
or the leased job row, never from client input."""

import hashlib
import secrets
import uuid
from datetime import date, datetime, timedelta
from typing import Any

from sqlalchemy import func, insert, select, text
from sqlalchemy.orm import Session

from chronos_x.chronos.interfaces import CovariateBook
from chronos_x.core.clock import origin_instant
from chronos_x.core.errors import ApiError, not_found
from chronos_x.core.settings import get_settings
from chronos_x.db.models import (
    Covariate,
    Import,
    Observation,
    QualityIssue,
    Series,
    Snapshot,
    SnapshotRow,
    Tenant,
)
from chronos_x.ingestion.covariates import parse_covariates
from chronos_x.ingestion.revisions import Revision, snapshot_digest
from chronos_x.ingestion.validate import PARSERS, FileRejected, Issue
from chronos_x.observability import metrics


def workspace_cutoff(tenant: Tenant) -> datetime:
    """Evening of the simulated business date: the latest instant the workspace may see."""
    if tenant.sim_date is None:
        raise ApiError(409, "no_clock", "workspace has no simulated date; run the seed first")
    return origin_instant(tenant.sim_date)


def get_owned[T](s: Session, model: type[T], tenant_id: uuid.UUID, obj_id: object, kind: str) -> T:
    try:
        key = uuid.UUID(str(obj_id))
    except ValueError:
        raise not_found(kind) from None
    obj = s.get(model, key)
    if obj is None or getattr(obj, "tenant_id", None) != tenant_id:
        raise not_found(kind)
    return obj


def _store_raw(tenant_id: uuid.UUID, raw: bytes) -> str:
    # Random server-side name, outside any web root; the client filename is never a path.
    key = f"{tenant_id}/{secrets.token_hex(16)}.bin"
    path = get_settings().data_dir / "raw" / key
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        path.write_bytes(raw)
    except OSError as e:
        path.unlink(missing_ok=True)
        raise ApiError(
            503, "storage_unavailable", "the file could not be stored", retryable=True
        ) from e
    return key


def load_raw(imp: Import) -> bytes:
    if imp.raw_deleted_at:
        raise ApiError(
            410, "raw_expired", "retention removed the raw file; its digest and rows remain"
        )
    raw = (get_settings().data_dir / "raw" / imp.raw_key).read_bytes()
    if hashlib.sha256(raw).hexdigest() != imp.sha256:
        raise ApiError(409, "raw_corrupted", "stored raw file does not match its recorded digest")
    return raw


def _one_import_at_a_time(s: Session, tenant_id: uuid.UUID) -> None:
    """Uploads and stream partitions compare with stored rows, then insert. Held until commit."""
    s.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:t, 0))"), {"t": f"import:{tenant_id}"})  # fmt: skip


def import_file(
    s: Session, tenant_id: uuid.UUID, actor_id: uuid.UUID, filename: str, raw: bytes,
    kind: str = "csv", timezone: str = "UTC", received_at: datetime | None = None,
    mapping: dict[str, str | None] | None = None,
) -> Import:  # fmt: skip
    """Validate and append observations. `received_at` marks a live import: rows become visible no
    earlier than that instant. Without it the import is retrospective (receipt = availability)."""
    st = get_settings()
    if len(raw) > st.max_upload_bytes:
        raise ApiError(413, "too_large", f"upload exceeds {st.max_upload_bytes} bytes")
    imp = Import(tenant_id=tenant_id, filename=filename[-255:], raw_key=_store_raw(tenant_id, raw),
                 sha256=hashlib.sha256(raw).hexdigest(), size_bytes=len(raw), kind=kind,
                 mode="live" if received_at else "retrospective", received_at=received_at,
                 status="rejected", created_by=actor_id, mapping=mapping)  # fmt: skip
    s.add(imp)
    s.flush()
    try:
        parsed = PARSERS[kind](raw, st.max_upload_rows, mapping)
    except FileRejected as e:
        s.add(QualityIssue(tenant_id=tenant_id, import_id=imp.id, severity="error", code=e.code,
                           message=str(e)))  # fmt: skip
        return imp
    issues: list[Issue] = parsed.issues
    imp.rows_total = parsed.rows_total

    _one_import_at_a_time(s, tenant_id)
    series = {x.key: x for x in s.scalars(select(Series).where(Series.tenant_id == tenant_id))}
    keys = {(e.source, e.event_id) for e in parsed.events}
    existing = {
        (src, eid): (dig, sid, per, rev)
        for src, eid, dig, sid, per, rev in s.execute(
            select(Observation.source, Observation.event_id, Observation.payload_digest,
                   Observation.series_id, Observation.period, Observation.revision)
            .where(Observation.tenant_id == tenant_id)
        )
        if (src, eid) in keys
    }  # fmt: skip
    slots: set[tuple[uuid.UUID, date, int]] = {
        (sid, per, rev)
        for sid, per, rev in s.execute(select(Observation.series_id, Observation.period, Observation.revision)
                                       .where(Observation.tenant_id == tenant_id))
    }  # fmt: skip
    accepted = duplicates = late = 0
    for ev in parsed.events:
        prior = existing.get((ev.source, ev.event_id))
        if prior is not None:
            if prior[0] == ev.digest:
                duplicates += 1
            else:
                issues.append(Issue("error", "conflict", f"event_id {ev.event_id} already stored "
                                    "with a different body", ev.series_key, ev.period))  # fmt: skip
            continue
        ser = series.get(ev.series_key)
        if ser is None:
            ser = series[ev.series_key] = Series(tenant_id=tenant_id, key=ev.series_key,
                                                 unit=ev.unit, timezone=timezone)  # fmt: skip
            s.add(ser)
            s.flush()
        if ser.unit != ev.unit:
            issues.append(Issue("error", "unit_change", f"series unit is {ser.unit}, row has "
                                f"{ev.unit}", ev.series_key, ev.period))  # fmt: skip
            continue
        if (ser.id, ev.period, ev.revision) in slots:
            issues.append(Issue("error", "revision_conflict", "series/period/revision already "
                                "stored", ev.series_key, ev.period))  # fmt: skip
            continue
        received = received_at or ev.available_at
        s.add(Observation(tenant_id=tenant_id, series_id=ser.id, period=ev.period,
                          revision=ev.revision, value=ev.value, censored=ev.censored,
                          event_id=ev.event_id, source=ev.source, event_at=ev.event_at,
                          available_at=ev.available_at, received_at=received,
                          visible_at=max(ev.available_at, received), payload_digest=ev.digest,
                          import_id=imp.id))  # fmt: skip
        slots.add((ser.id, ev.period, ev.revision))
        accepted += 1
        late += ev.available_at - ev.event_at > timedelta(hours=48)
    for i in issues:
        s.add(QualityIssue(tenant_id=tenant_id, import_id=imp.id, severity=i.severity, code=i.code,
                           message=i.message[:2000], series_key=i.series_key, period=i.period,
                           row_number=i.row_number, raw=i.raw))  # fmt: skip
    imp.rows_accepted, imp.rows_duplicate = accepted, duplicates
    imp.rows_rejected = sum(i.severity == "error" for i in issues)
    imp.status = "accepted" if imp.rows_rejected == 0 else ("partial" if accepted else "rejected")
    for outcome, n in (
        ("accepted", accepted),
        ("duplicate", duplicates),
        ("rejected", imp.rows_rejected),
    ):
        metrics.INGEST.labels(outcome).inc(n)
    metrics.LATE.inc(late)
    return imp


def import_covariates(
    s: Session, tenant_id: uuid.UUID, actor_id: uuid.UUID, filename: str, raw: bytes
) -> Import:
    imp = Import(tenant_id=tenant_id, filename=filename[-255:], raw_key=_store_raw(tenant_id, raw),
                 sha256=hashlib.sha256(raw).hexdigest(), size_bytes=len(raw), kind="covariates",
                 mode="retrospective", status="rejected", created_by=actor_id)  # fmt: skip
    s.add(imp)
    s.flush()
    try:
        parsed = parse_covariates(raw, get_settings().max_upload_rows)
    except FileRejected as e:
        s.add(QualityIssue(tenant_id=tenant_id, import_id=imp.id, severity="error", code=e.code,
                           message=str(e)))  # fmt: skip
        return imp
    _one_import_at_a_time(s, tenant_id)
    ids = {k: i for i, k in s.execute(select(Series.id, Series.key).where(Series.tenant_id == tenant_id))}  # fmt: skip
    stored = {
        (sid, name, day, at): value
        for sid, name, day, at, value in s.execute(
            select(Covariate.series_id, Covariate.name, Covariate.target_date, Covariate.visible_at,
                   Covariate.value).where(Covariate.tenant_id == tenant_id))
    }  # fmt: skip
    issues, new, duplicates = parsed.issues, [], 0
    for r in parsed.rows:
        sid = ids.get(r.series_key)
        if sid is None:
            issues.append(Issue("error", "unknown_series", "import observations for this series first",
                                r.series_key, r.target_date))  # fmt: skip
            continue
        prior = stored.get((sid, r.name, r.target_date, r.issued_at))
        if prior is None:
            new.append({"tenant_id": tenant_id, "series_id": sid, "name": r.name, "value": r.value,
                        "target_date": r.target_date, "visible_at": r.issued_at, "import_id": imp.id})  # fmt: skip
        elif prior == r.value:
            duplicates += 1
        else:
            issues.append(Issue("error", "conflict", "a different value is stored for this vintage",
                                r.series_key, r.target_date))  # fmt: skip
    if new:
        s.execute(insert(Covariate), new)
    s.add_all(QualityIssue(tenant_id=tenant_id, import_id=imp.id, severity=i.severity, code=i.code,
                           message=i.message[:2000], series_key=i.series_key, period=i.period,
                           row_number=i.row_number) for i in issues[:1000])  # fmt: skip
    imp.rows_total, imp.rows_accepted = parsed.rows_total, len(new)
    imp.rows_duplicate, imp.rows_rejected = duplicates, len(issues)
    imp.status = "accepted" if not issues else ("partial" if new else "rejected")
    return imp


def covariate_book(
    s: Session, tenant_id: uuid.UUID, series_id: uuid.UUID, cutoff: datetime
) -> CovariateBook | None:
    rows = s.execute(
        select(Covariate.name, Covariate.target_date, Covariate.value, Covariate.visible_at)
        .where(Covariate.tenant_id == tenant_id, Covariate.series_id == series_id,
               Covariate.visible_at <= cutoff)
    ).all()  # fmt: skip
    return CovariateBook.from_rows([(n, d, v, a) for n, d, v, a in rows]) if rows else None


def create_snapshot(
    s: Session, tenant_id: uuid.UUID, actor_id: uuid.UUID, cutoff: datetime
) -> Snapshot:
    snap = Snapshot(tenant_id=tenant_id, cutoff=cutoff, digest="", row_count=0, created_by=actor_id)
    s.add(snap)
    s.flush()
    s.execute(
        text("""
        INSERT INTO snapshot_rows (snapshot_id, observation_id, tenant_id)
        SELECT :sid, id, tenant_id FROM (
            SELECT DISTINCT ON (series_id, period) id, tenant_id, value
            FROM observations
            WHERE tenant_id = :t AND visible_at <= :cutoff
            ORDER BY series_id, period, revision DESC, visible_at DESC, id DESC
        ) latest WHERE value IS NOT NULL
        """),
        {"sid": snap.id, "t": tenant_id, "cutoff": cutoff},
    )
    pts = snapshot_points(s, tenant_id, snap.id)
    snap.row_count = len(pts)
    snap.digest = snapshot_digest({(k, p): (r, v) for (k, p), (r, v, _, _) in pts.items()})
    return snap


def snapshot_points(
    s: Session, tenant_id: uuid.UUID, snapshot_id: uuid.UUID, series_id: uuid.UUID | None = None
) -> dict[tuple[str, date], tuple[int, float, bool, datetime]]:
    q = (
        select(Series.key, Observation.period, Observation.revision, Observation.value,
               Observation.censored, Observation.visible_at)
        .join(SnapshotRow, SnapshotRow.observation_id == Observation.id)
        .join(Series, (Series.id == Observation.series_id) & (Series.tenant_id == tenant_id))
        .where(SnapshotRow.snapshot_id == snapshot_id, SnapshotRow.tenant_id == tenant_id)
    )  # fmt: skip
    if series_id is not None:
        q = q.where(Observation.series_id == series_id)
    # Snapshot rows never reference tombstones (value IS NOT NULL in create_snapshot).
    return {(k, p): (r, float(v), c, va) for k, p, r, v, c, va in s.execute(q)}  # type: ignore[arg-type]


def ledger(
    s: Session, tenant_id: uuid.UUID, series_id: uuid.UUID, cutoff: datetime
) -> list[Revision]:
    rows = s.execute(
        select(Series.key, Observation.period, Observation.revision, Observation.value,
               Observation.visible_at, Observation.censored)
        .join(Series, Series.id == Observation.series_id)
        .where(Observation.tenant_id == tenant_id, Observation.series_id == series_id,
               Observation.visible_at <= cutoff)
    )  # fmt: skip
    return [Revision(*r) for r in rows]


def series_summary(s: Session, tenant_id: uuid.UUID, cutoff: datetime) -> list[dict[str, Any]]:
    visible = Observation.visible_at <= cutoff
    rows = s.execute(
        select(Series.id, Series.key, Series.unit, Series.timezone,
               func.count(func.distinct(Observation.period)).filter(visible),
               func.min(Observation.period).filter(visible),
               func.max(Observation.period).filter(visible),
               func.count().filter(visible & (Observation.revision > 1)))
        .outerjoin(Observation, (Observation.series_id == Series.id)
                   & (Observation.tenant_id == Series.tenant_id))
        .where(Series.tenant_id == tenant_id).group_by(Series.id).order_by(Series.key)
    )  # fmt: skip
    return [
        {"id": str(i), "key": k, "unit": u, "timezone": tz, "periods": n,
         "first_period": f, "last_period": last, "corrections": c}
        for i, k, u, tz, n, f, last, c in rows
    ]  # fmt: skip

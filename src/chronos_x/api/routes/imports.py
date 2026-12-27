import json
from datetime import datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Form, UploadFile
from pydantic import AwareDatetime, Field, Json
from sqlalchemy import select
from sqlalchemy.orm import Session

from chronos_x.api.dependencies import RequestBody, db, require
from chronos_x.auth.permissions import IMPORT, RAW, READ
from chronos_x.auth.sessions import Principal
from chronos_x.core.errors import ApiError
from chronos_x.core.settings import get_settings
from chronos_x.db import repositories as repo
from chronos_x.db.models import Import, QualityIssue, Tenant
from chronos_x.fixtures.generate import CSV_COLUMNS
from chronos_x.ingestion.replay import replay
from chronos_x.ingestion.validate import FileRejected, preview
from chronos_x.observability.audit import audit

router = APIRouter(tags=["imports"])
ALLOWED_TYPES = {
    "text/csv", "application/vnd.ms-excel", "application/octet-stream",
    "application/vnd.apache.parquet", "",
}  # fmt: skip


def _import_out(i: Import) -> dict[str, Any]:
    return {"id": str(i.id), "filename": i.filename, "status": i.status, "mode": i.mode, "kind": i.kind,
            "sha256": i.sha256, "size_bytes": i.size_bytes, "rows_total": i.rows_total,
            "rows_accepted": i.rows_accepted, "rows_rejected": i.rows_rejected,
            "rows_duplicate": i.rows_duplicate, "mapping": i.mapping, "created_at": i.created_at}  # fmt: skip


def _run_import(
    s: Session,
    p: Principal,
    name: str,
    raw: bytes,
    kind: str,
    received_at: datetime | None = None,
    mapping: dict[str, str | None] | None = None,
) -> dict[str, Any]:
    if kind == "covariates":
        imp = repo.import_covariates(s, p.tenant_id, p.identity_id, name, raw)
    else:
        imp = repo.import_file(
            s, p.tenant_id, p.identity_id, name, raw, kind, received_at=received_at, mapping=mapping
        )
    s.flush()
    audit(s, "import", imp.status, tenant_id=p.tenant_id, actor_id=p.identity_id,
          object_type="import", object_id=imp.id, accepted=imp.rows_accepted,
          rejected=imp.rows_rejected)  # fmt: skip
    s.refresh(imp)
    return _import_out(imp)


def _read(file: UploadFile, formats: set[str]) -> tuple[str, str, bytes]:
    """(safe name, format, bytes) of an accepted upload."""
    name = (file.filename or "upload.csv").replace("\\", "/").rsplit("/", 1)[-1]
    suffix = name.lower().rsplit(".", 1)[-1]
    if suffix not in formats or (file.content_type or "") not in ALLOWED_TYPES:
        raise ApiError(415, "unsupported_type", f"accepted formats: {', '.join(sorted(formats))}")
    limit = get_settings().max_upload_bytes
    raw = file.file.read(limit + 1)  # bounded read: never buffer more than the limit
    if len(raw) > limit:
        raise ApiError(413, "too_large", f"upload exceeds {limit} bytes")
    return name, suffix, raw


@router.post("/imports", status_code=201)
def upload(file: UploadFile, kind: Literal["observations", "covariates"] = "observations",
           mapping: Annotated[Json[dict[str, str | None]] | None, Form()] = None,
           p: Principal = Depends(require(IMPORT)),
           s: Session = Depends(db, scope="function")) -> dict[str, Any]:  # fmt: skip
    """`mapping` names the file's column for every contract column, or null for its documented
    default. It is stored with the import."""
    name, suffix, raw = _read(file, {"csv"} if kind == "covariates" else {"csv", "parquet"})
    if mapping is not None and (
        kind == "covariates"
        or set(mapping) != set(CSV_COLUMNS)
        or any(len(v or "") > 256 for v in mapping.values())
    ):
        raise ApiError(422, "bad_mapping", f"map exactly these columns: {', '.join(CSV_COLUMNS)}")
    return _run_import(s, p, name, raw, kind if kind == "covariates" else suffix, mapping=mapping)


@router.post("/imports/preview")
def preview_upload(file: UploadFile, p: Principal = Depends(require(IMPORT))) -> dict[str, Any]:
    """Columns, five rows and a suggested mapping. The file is not stored."""
    _, suffix, raw = _read(file, {"csv", "parquet"})
    try:
        return preview(raw, suffix)
    except FileRejected as e:
        raise ApiError(422, e.code, str(e)) from e


@router.post("/imports/sample", status_code=201)
def import_sample(
    p: Principal = Depends(require(IMPORT)), s: Session = Depends(db, scope="function")
) -> dict[str, Any]:
    """Import this workspace's generated SYNTHETIC file through the same validation path."""
    path = get_settings().data_dir / "seed" / f"{p.tenant_slug}.csv"
    if not path.is_file():
        raise ApiError(409, "not_seeded", "no seeded sample for this workspace; run scripts/seed")
    out = _run_import(s, p, path.name, path.read_bytes(), "csv")
    extra = path.with_name(f"{p.tenant_slug}-covariates.csv")
    if extra.is_file():
        _run_import(s, p, extra.name, extra.read_bytes(), "covariates")
    return out


class EventsIn(RequestBody):
    events: list[dict[str, str | int | float | bool | None]] = Field(min_length=1, max_length=5000)


@router.post("/events/batch", status_code=201)
def events_batch(body: EventsIn, p: Principal = Depends(require(IMPORT)),
                 s: Session = Depends(db, scope="function")) -> dict[str, Any]:  # fmt: skip
    """Live revision events. Receipt is the workspace clock, so nothing appears in earlier cutoffs."""
    tenant = s.get(Tenant, p.tenant_id)
    assert tenant
    raw = json.dumps(body.events).encode()
    return _run_import(s, p, "events.json", raw, "events", repo.workspace_cutoff(tenant))


class ReplayIn(RequestBody):
    cutoff: AwareDatetime | None = None
    seed: int = Field(default=42, ge=0, le=2**31 - 1)


@router.post("/replays", status_code=201)
def replay_ledger(body: ReplayIn, p: Principal = Depends(require(IMPORT)),
                  s: Session = Depends(db, scope="function")) -> dict[str, Any]:  # fmt: skip
    """Re-parse every stored raw file, shuffle the events and compare with a database snapshot."""
    tenant = s.get(Tenant, p.tenant_id)
    assert tenant
    cutoff = body.cutoff or repo.workspace_cutoff(tenant)
    if cutoff > repo.workspace_cutoff(tenant):
        raise ApiError(422, "future_cutoff", "cutoff is after the workspace clock")
    files = s.scalars(select(Import).where(Import.tenant_id == p.tenant_id, Import.kind != "covariates")
                      .order_by(Import.created_at, Import.id)).all()  # fmt: skip
    digest, rows, events = replay(((i.kind, repo.load_raw(i), i.received_at, i.mapping) for i in files), cutoff,
                                  get_settings().max_upload_rows, body.seed)  # fmt: skip
    snap = repo.create_snapshot(s, p.tenant_id, p.identity_id, cutoff)
    match = digest == snap.digest
    audit(s, "replay", "success" if match else "mismatch", tenant_id=p.tenant_id,
          actor_id=p.identity_id, object_type="snapshot", object_id=snap.id)  # fmt: skip
    return {"cutoff": cutoff, "files": len(files), "events": events, "rows": rows, "seed": body.seed,
            "replay_digest": digest, "snapshot_id": str(snap.id), "snapshot_digest": snap.digest,
            "match": match}  # fmt: skip


@router.get("/imports")
def list_imports(
    p: Principal = Depends(require(READ)), s: Session = Depends(db, scope="function")
) -> list[dict[str, Any]]:
    rows = s.scalars(select(Import).where(Import.tenant_id == p.tenant_id)
                     .order_by(Import.created_at.desc()).limit(50))  # fmt: skip
    return [_import_out(i) for i in rows]


@router.get("/imports/{import_id}/issues")
def issues(
    import_id: str,
    p: Principal = Depends(require(READ)),
    s: Session = Depends(db, scope="function"),
) -> dict[str, Any]:
    imp = repo.get_owned(s, Import, p.tenant_id, import_id, "import")
    rows = s.scalars(select(QualityIssue).where(QualityIssue.tenant_id == p.tenant_id,
                                                QualityIssue.import_id == imp.id)
                     .order_by(QualityIssue.severity, QualityIssue.id).limit(500))  # fmt: skip
    show_raw = RAW in p.permissions
    return {"import": _import_out(imp), "issues": [
        {"severity": i.severity, "code": i.code, "message": i.message, "series_key": i.series_key,
         "period": i.period, "row_number": i.row_number, "raw": i.raw if show_raw else None}
        for i in rows]}  # fmt: skip

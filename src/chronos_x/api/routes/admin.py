import csv
import io
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

from fastapi import APIRouter, Depends
from fastapi.responses import StreamingResponse
from pydantic import Field
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from chronos_x.api.dependencies import RequestBody, db, require, require_recent
from chronos_x.auth.permissions import AUDIT, EXPORT, MANAGE, READ, ROLE_PERMISSIONS, effective
from chronos_x.auth.sessions import Principal
from chronos_x.core.config import limit, load_config
from chronos_x.core.errors import ApiError, not_found
from chronos_x.db import repositories as repo
from chronos_x.db.models import (
    AuditEvent,
    ExportRequest,
    Forecast,
    Identity,
    Membership,
    Run,
    RunMetric,
    Series,
    Tenant,
)
from chronos_x.db.models import Session as DbSession
from chronos_x.observability import checkpoints
from chronos_x.observability.audit import audit

router = APIRouter(tags=["administration"])
EXPORT_TTL = timedelta(minutes=15)


def safe_cell(v: object) -> object:
    """Text that a spreadsheet would run as a formula gets a leading apostrophe; numbers stay numbers."""
    if isinstance(v, str) and v[:1] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + v
    return v


class ExportIn(RequestBody):
    run_id: uuid.UUID
    kind: Literal["forecasts", "metrics"] = "forecasts"


@router.post("/exports", status_code=201)
def create_export(body: ExportIn, p: Principal = Depends(require_recent(EXPORT)),
                  s: Session = Depends(db, scope="function")) -> dict[str, Any]:  # fmt: skip
    run = repo.get_owned(s, Run, p.tenant_id, body.run_id, "run")
    if run.state != "SUCCEEDED":
        raise ApiError(409, "not_ready", f"run is {run.state}")
    row = ExportRequest(tenant_id=p.tenant_id, kind=body.kind, run_id=run.id, created_by=p.identity_id,
                        expires_at=datetime.now(UTC) + EXPORT_TTL)  # fmt: skip
    s.add(row)
    s.flush()
    audit(s, "export_request", "success", tenant_id=p.tenant_id, actor_id=p.identity_id,
          object_type="export", object_id=row.id, kind=body.kind)  # fmt: skip
    return {"id": str(row.id), "kind": row.kind, "expires_at": row.expires_at,
            "download_url": f"/api/v1/exports/{row.id}/download"}  # fmt: skip


@router.get("/exports/{export_id}/download")
def download(export_id: str, p: Principal = Depends(require(EXPORT)),
             s: Session = Depends(db, scope="function")) -> StreamingResponse:  # fmt: skip
    """Permission is checked again here, so a right revoked after the request denies the bytes."""
    e = repo.get_owned(s, ExportRequest, p.tenant_id, export_id, "export")
    if e.created_by != p.identity_id:
        raise not_found("export")
    if e.expires_at <= datetime.now(UTC):
        raise ApiError(410, "export_expired", "request the export again")
    tenant = s.get(Tenant, p.tenant_id)
    assert tenant
    cap = limit(tenant.limits, "export_rows")
    units: dict[uuid.UUID, tuple[str, str]] = {i: (k, u) for i, k, u in s.execute(select(Series.id, Series.key, Series.unit).where(Series.tenant_id == p.tenant_id))}  # fmt: skip
    if e.kind == "forecasts":
        header = ["series", "unit", "model", "target_date", "lead", "quantile", "value"]
        rows: list[list[object]] = [
            [*units[f.series_id], f.model, f.target_date.isoformat(), f.lead, f.quantile, round(f.value, 3)]
            for f in s.scalars(select(Forecast).where(Forecast.tenant_id == p.tenant_id, Forecast.run_id == e.run_id)
                               .order_by(Forecast.series_id, Forecast.model, Forecast.target_date, Forecast.quantile)
                               .limit(cap + 1))]  # fmt: skip
    else:
        header = ["series", "model", "lead", "metric", "value", "n"]
        rows = [[units[m.series_id][0] if m.series_id else "all", m.model, m.lead if m.lead is not None else "all",
                 m.metric, "" if m.value is None else m.value, m.n]
                for m in s.scalars(select(RunMetric).where(RunMetric.tenant_id == p.tenant_id, RunMetric.run_id == e.run_id)
                                   .order_by(RunMetric.id).limit(cap + 1))]  # fmt: skip
    if len(rows) > cap:
        raise ApiError(413, "export_too_large", f"more than {cap} rows; narrow the run")
    audit(s, "export_download", "success", tenant_id=p.tenant_id, actor_id=p.identity_id,
          object_type="export", object_id=e.id, rows=len(rows))  # fmt: skip

    def stream() -> Iterator[str]:
        buf = io.StringIO()
        w = csv.writer(buf, lineterminator="\r\n")
        table: list[list[object]] = [list(header), *rows]
        for r in table:
            w.writerow([safe_cell(v) for v in r])
            if buf.tell() > 64_000:
                yield buf.getvalue()
                buf.seek(0)
                buf.truncate()
        yield buf.getvalue()

    name = f"chronos-{e.kind}-{str(e.run_id)[:8]}.csv"
    return StreamingResponse(stream(), media_type="text/csv; charset=utf-8",
                             headers={"content-disposition": f'attachment; filename="{name}"'})  # fmt: skip


@router.get("/audit")
def audit_trail(action: str | None = None, outcome: str | None = None, before: int | None = None, limit_: int = 50,
                p: Principal = Depends(require(AUDIT)), s: Session = Depends(db, scope="function")) -> dict[str, Any]:  # fmt: skip
    q = select(AuditEvent).where(AuditEvent.tenant_id == p.tenant_id)
    if action:
        q = q.where(AuditEvent.action == action)
    if outcome:
        q = q.where(AuditEvent.outcome == outcome)
    if before:
        q = q.where(AuditEvent.id < before)
    n = max(1, min(limit_, 200))
    rows = s.scalars(q.order_by(AuditEvent.id.desc()).limit(n)).all()
    names = {i: d for i, d in s.execute(select(Identity.id, Identity.display_name))}
    actions = s.scalars(select(AuditEvent.action).where(AuditEvent.tenant_id == p.tenant_id).distinct()).all()  # fmt: skip
    return {"items": [{"id": e.id, "at": e.created_at, "actor": names.get(e.actor_id) if e.actor_id else None,
                       "action": e.action, "outcome": e.outcome, "object_type": e.object_type,
                       "object_id": e.object_id, "detail": e.detail} for e in rows],
            "actions": sorted(actions), "next_cursor": rows[-1].id if len(rows) == n else None}  # fmt: skip


@router.get("/audit/integrity")
def integrity(p: Principal = Depends(require(AUDIT)), s: Session = Depends(db, scope="function")) -> dict[str, Any]:  # fmt: skip
    """Recompute this tenant's digest and compare it with the newest signed checkpoint."""
    return checkpoints.verify(s, p.tenant_id)


@router.get("/members")
def members(p: Principal = Depends(require(MANAGE)), s: Session = Depends(db, scope="function")) -> list[dict[str, Any]]:  # fmt: skip
    rows = s.execute(select(Membership, Identity.email, Identity.display_name)
                     .join(Identity, Identity.id == Membership.identity_id)
                     .where(Membership.tenant_id == p.tenant_id).order_by(Identity.email))  # fmt: skip
    return [{"id": str(m.identity_id), "email": e, "display_name": d, "role": m.role, "revoked": m.revoked,
             "defaults": sorted(ROLE_PERMISSIONS[m.role]), "permissions": sorted(effective(m.role, m.revoked))}
            for m, e, d in rows]  # fmt: skip


class MemberIn(RequestBody):
    role: Literal["viewer", "analyst", "ml_engineer", "reviewer", "tenant_admin", "auditor"] | None = None  # fmt: skip
    revoked: list[str] | None = Field(default=None, max_length=20)
    sign_out: bool = False


@router.patch("/members/{identity_id}")
def change_member(identity_id: uuid.UUID, body: MemberIn, p: Principal = Depends(require_recent(MANAGE)),
                  s: Session = Depends(db, scope="function")) -> dict[str, Any]:  # fmt: skip
    m = s.get(Membership, (p.tenant_id, identity_id), with_for_update=True)
    if m is None:
        raise not_found("member")
    if identity_id == p.identity_id:
        raise ApiError(403, "self_change", "another administrator must change your own access")
    if body.revoked is not None:
        known = {x for perms in ROLE_PERMISSIONS.values() for x in perms}
        if unknown := set(body.revoked) - known:
            raise ApiError(422, "validation", f"unknown permissions {sorted(unknown)}")
        m.revoked = sorted(set(body.revoked))
    changed_role = body.role is not None and body.role != m.role
    if body.role:
        m.role = body.role
    if changed_role or body.sign_out:  # a new privilege level always starts with a new session
        s.execute(update(DbSession).where(DbSession.tenant_id == p.tenant_id, DbSession.identity_id == identity_id,
                                          DbSession.revoked_at.is_(None)).values(revoked_at=datetime.now(UTC)))  # fmt: skip
    audit(s, "member_change", "success", tenant_id=p.tenant_id, actor_id=p.identity_id, object_type="identity",
          object_id=identity_id, role=m.role, revoked=m.revoked, signed_out=changed_role or body.sign_out)  # fmt: skip
    return {"id": str(identity_id), "role": m.role, "revoked": m.revoked, "permissions": sorted(effective(m.role, m.revoked))}  # fmt: skip


@router.get("/settings")
def workspace_settings(p: Principal = Depends(require(READ)), s: Session = Depends(db, scope="function")) -> dict[str, Any]:  # fmt: skip
    tenant = s.get(Tenant, p.tenant_id)
    assert tenant
    cfg = load_config("limits")
    return {"limits": {k: {"value": limit(tenant.limits, k), "default": v, "ceiling": cfg["ceiling"][k]}
                       for k, v in cfg["defaults"].items()}}  # fmt: skip


@router.put("/settings/limits")
def change_limits(body: dict[str, int], p: Principal = Depends(require(MANAGE)),
                  s: Session = Depends(db, scope="function")) -> dict[str, Any]:  # fmt: skip
    ceiling = load_config("limits")["ceiling"]
    bad = {k: f"must be 1 to {ceiling.get(k, 0)}" for k, v in body.items() if not 1 <= v <= ceiling.get(k, 0)}  # fmt: skip
    if bad:
        raise ApiError(422, "validation", "limits out of range", field_errors=bad)
    tenant = s.get(Tenant, p.tenant_id, with_for_update=True)
    assert tenant
    tenant.limits = tenant.limits | body
    audit(s, "limits_change", "success", tenant_id=p.tenant_id, actor_id=p.identity_id, limits=body)
    return workspace_settings(p, s)

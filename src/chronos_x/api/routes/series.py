from datetime import datetime
from typing import Any

import numpy as np
from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from chronos_x.analytics.diagnostics import acf, diagnose
from chronos_x.api.dependencies import RequestBody, db, require
from chronos_x.auth.permissions import FORECAST, RAW, READ
from chronos_x.auth.sessions import Principal
from chronos_x.chronos.interfaces import History
from chronos_x.core.errors import ApiError
from chronos_x.db import repositories as repo
from chronos_x.db.models import Series, Snapshot, Tenant
from chronos_x.ingestion.revisions import latest_as_of
from chronos_x.observability.audit import audit

router = APIRouter(tags=["series"])


def _cutoff(s: Session, p: Principal, as_of: datetime | None) -> datetime:
    """Requested cutoff, never later than the workspace clock (no peeking at the future)."""
    tenant = s.get(Tenant, p.tenant_id)
    assert tenant
    limit = repo.workspace_cutoff(tenant)
    if as_of is None:
        return limit
    if as_of.tzinfo is None:
        raise ApiError(
            422, "validation", "as_of must include a UTC offset", field_errors={"as_of": "naive"}
        )
    if as_of > limit:
        raise ApiError(422, "future_cutoff", "as_of is after the workspace clock",
                       field_errors={"as_of": f"must be <= {limit.isoformat()}"})  # fmt: skip
    return as_of


@router.get("/series")
def list_series(as_of: datetime | None = None, p: Principal = Depends(require(READ)),
                s: Session = Depends(db, scope="function")) -> dict[str, Any]:  # fmt: skip
    cutoff = _cutoff(s, p, as_of)
    return {"as_of": cutoff, "items": repo.series_summary(s, p.tenant_id, cutoff)}


@router.get("/series/{series_id}/history")
def history(series_id: str, as_of: datetime | None = None, p: Principal = Depends(require(RAW)),
            s: Session = Depends(db, scope="function")) -> dict[str, Any]:  # fmt: skip
    ser = repo.get_owned(s, Series, p.tenant_id, series_id, "series")
    cutoff = _cutoff(s, p, as_of)
    led = repo.ledger(s, p.tenant_id, ser.id, cutoff)
    latest = latest_as_of(led, cutoff)
    first = {}
    for r in led:
        if r.revision == 1:
            first[r.period] = r.value
    points = [{"period": per, "value": r.value, "revision": r.revision, "censored": r.censored,
               "first_value": first.get(per) if r.revision > 1 else None}
              for (_, per), r in sorted(latest.items(), key=lambda kv: kv[0][1])]  # fmt: skip
    return {"series": {"id": str(ser.id), "key": ser.key, "unit": ser.unit, "timezone": ser.timezone},
            "as_of": cutoff, "points": points}  # fmt: skip


@router.get("/series/{series_id}/profile")
def profile(series_id: str, as_of: datetime | None = None, p: Principal = Depends(require(READ)),
            s: Session = Depends(db, scope="function")) -> dict[str, Any]:  # fmt: skip
    """Aggregate as-of EDA (no raw rows): coverage, weekday profile and autocorrelation."""
    ser = repo.get_owned(s, Series, p.tenant_id, series_id, "series")
    cutoff = _cutoff(s, p, as_of)
    pts = latest_as_of(repo.ledger(s, p.tenant_id, ser.id, cutoff), cutoff)
    if not pts:
        return {"series_key": ser.key, "as_of": cutoff, "days": 0}
    h = History.from_points({per: (r.value, r.censored) for (_, per), r in pts.items()})  # type: ignore[misc]
    y = h.values
    dows = np.array([(h.start.weekday() + i) % 7 for i in range(len(y))])
    q = np.nanquantile(y, [0.05, 0.25, 0.5, 0.75, 0.95]).tolist()
    return {
        "series_key": ser.key, "unit": ser.unit, "as_of": cutoff, "first": h.start, "last": h.last,
        "days": len(y), "missing": int(np.isnan(y).sum()), "censored": int(h.censored.sum()),
        "zeros": int((y == 0).sum()), "mean": float(np.nanmean(y)), "std": float(np.nanstd(y)),
        "quantiles": dict(zip(["p05", "p25", "p50", "p75", "p95"], q, strict=True)),
        "weekday_mean": [float(np.nanmean(y[dows == d])) for d in range(7)],
        "acf": acf(y, 28),
    }  # fmt: skip


@router.get("/series/{series_id}/diagnostics")
def diagnostics(series_id: str, as_of: datetime | None = None, p: Principal = Depends(require(RAW)),
                s: Session = Depends(db, scope="function")) -> dict[str, Any]:  # fmt: skip
    """STL, ACF/PACF, unit-root tests, calendar heatmaps. Needs raw access: components reveal rows."""
    ser = repo.get_owned(s, Series, p.tenant_id, series_id, "series")
    cutoff = _cutoff(s, p, as_of)
    led = repo.ledger(s, p.tenant_id, ser.id, cutoff)
    pts = latest_as_of(led, cutoff)
    if not pts:
        raise ApiError(409, "no_data", "no observations are visible at this cutoff")
    h = History.from_points({per: (r.value, r.censored) for (_, per), r in pts.items()})  # type: ignore[misc]
    return {"series_key": ser.key, "unit": ser.unit, "as_of": cutoff} | diagnose(h, led)


class SnapshotIn(RequestBody):
    as_of: datetime | None = None


def _snap_out(snap: Snapshot) -> dict[str, Any]:
    return {"id": str(snap.id), "cutoff": snap.cutoff, "digest": snap.digest,
            "row_count": snap.row_count, "created_at": snap.created_at}  # fmt: skip


@router.post("/snapshots", status_code=201)
def create_snapshot(body: SnapshotIn, p: Principal = Depends(require(FORECAST)),
                    s: Session = Depends(db, scope="function")) -> dict[str, Any]:  # fmt: skip
    snap = repo.create_snapshot(s, p.tenant_id, p.identity_id, _cutoff(s, p, body.as_of))
    if snap.row_count == 0:
        raise ApiError(
            409, "empty_snapshot", "no observations are visible at this cutoff; import data first"
        )
    audit(s, "snapshot", "success", tenant_id=p.tenant_id, actor_id=p.identity_id,
          object_type="snapshot", object_id=snap.id, rows=snap.row_count)  # fmt: skip
    s.flush()
    s.refresh(snap)
    return _snap_out(snap)


@router.get("/snapshots/{snapshot_id}")
def get_snapshot(snapshot_id: str, p: Principal = Depends(require(READ)),
                 s: Session = Depends(db, scope="function")) -> dict[str, Any]:  # fmt: skip
    return _snap_out(repo.get_owned(s, Snapshot, p.tenant_id, snapshot_id, "snapshot"))


@router.get("/snapshots/{snapshot_id}/lineage")
def lineage(
    snapshot_id: str,
    p: Principal = Depends(require(READ)),
    s: Session = Depends(db, scope="function"),
) -> dict[str, Any]:
    snap = repo.get_owned(s, Snapshot, p.tenant_id, snapshot_id, "snapshot")
    pts = repo.snapshot_points(s, p.tenant_id, snap.id)
    per_series: dict[str, dict[str, Any]] = {}
    for (key, per), (rev, _, cens, vis) in pts.items():
        d = per_series.setdefault(key, {"rows": 0, "revised": 0, "censored": 0, "last_period": per,
                                        "latest_visible_at": vis})  # fmt: skip
        d["rows"] += 1
        d["revised"] += rev > 1
        d["censored"] += cens
        d["last_period"] = max(d["last_period"], per)
        d["latest_visible_at"] = max(d["latest_visible_at"], vis)
    return {"snapshot": _snap_out(snap), "rule": "latest non-tombstone revision per series/period "
            "with visible_at <= cutoff; visible_at = max(available_at, received_at)",
            "series": per_series}  # fmt: skip

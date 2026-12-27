import json
import time
import uuid
from collections.abc import Iterator
from typing import Any, Literal

from fastapi import APIRouter, Depends, Header, Request, Response
from fastapi.responses import StreamingResponse
from pydantic import Field, field_validator
from sqlalchemy import func, select, tuple_, update
from sqlalchemy.orm import Session

from chronos_x.api.dependencies import COOKIE, RequestBody, db, require
from chronos_x.api.submit import enqueue, run_out, submitted
from chronos_x.auth import sessions
from chronos_x.auth.permissions import FORECAST, READ
from chronos_x.auth.sessions import Principal
from chronos_x.chronos.interfaces import QUANTILES
from chronos_x.core.config import limit
from chronos_x.core.errors import ApiError, not_found
from chronos_x.db import repositories as repo
from chronos_x.db.models import Forecast, Run, RunEvent, RunMetric, Series, Snapshot, Tenant
from chronos_x.db.session import transaction
from chronos_x.janus.jobs import champion
from chronos_x.observability.audit import audit
from chronos_x.worker.dispatch import DEFAULT_MODELS, MODELS

router = APIRouter(tags=["runs"])
TERMINAL = {"SUCCEEDED", "FAILED", "CANCELLED"}


class ForecastIn(RequestBody):
    snapshot_id: uuid.UUID
    series_ids: list[uuid.UUID] | None = Field(default=None, max_length=50)
    horizon_days: int = Field(default=7, ge=1)
    quantiles: list[float] = Field(default=list(QUANTILES), min_length=3, max_length=15)
    models: list[str] = Field(default=DEFAULT_MODELS, min_length=1, max_length=len(MODELS))
    ensembles: bool = False
    champion: bool = Field(default=False, description="also forecast with the approved champion")
    budget: Literal["smoke", "local"] = "local"
    backtest_origins: int = Field(default=6, ge=0, le=12)
    window_days: int | None = Field(default=None, ge=120, le=3650,
                                    description="train on a sliding window; default: all visible history")  # fmt: skip
    seed: int = Field(default=42, ge=0, le=2**31 - 1)

    @field_validator("quantiles")
    @classmethod
    def _q(cls, v: list[float]) -> list[float]:
        if any(not 0 < q < 1 for q in v) or 0.5 not in v or len(set(v)) != len(v):
            raise ValueError("quantiles must be unique, in (0, 1) and include 0.5")
        return sorted(v)

    @field_validator("models")
    @classmethod
    def _m(cls, v: list[str]) -> list[str]:
        if unknown := set(v) - set(MODELS):
            raise ValueError(f"unknown models {sorted(unknown)}; available {sorted(MODELS)}")
        return list(dict.fromkeys(v))


def _submit(
    kind: str,
    body: ForecastIn,
    request: Request,
    response: Response,
    key: str,
    p: Principal,
    s: Session,
) -> dict[str, Any]:
    tenant = s.get(Tenant, p.tenant_id)
    assert tenant
    if body.horizon_days > (longest := limit(tenant.limits, "max_horizon_days")):
        raise ApiError(422, "validation", "horizon too long",
                       field_errors={"horizon_days": f"max {longest}"})  # fmt: skip
    snap = repo.get_owned(s, Snapshot, p.tenant_id, body.snapshot_id, "snapshot")
    owned = {x.id for x in s.scalars(select(Series).where(Series.tenant_id == p.tenant_id))}
    ids = body.series_ids or sorted(owned)
    if not set(ids) <= owned:
        raise not_found("series")
    params = body.model_dump(mode="json") | {
        "snapshot_id": str(snap.id),
        "series_ids": [str(i) for i in ids],
    }
    if body.champion:
        v = champion(s, p.tenant_id)
        if v is None:
            raise ApiError(409, "no_champion", "no approved model version exists")
        params |= {"champion_id": str(v.id), "champion_digest": v.artifact_digest}
    run, _ = enqueue(s, p, request, response, kind, params, key)
    return submitted(run, request)


@router.post("/forecasts", status_code=202)
def submit_forecast(body: ForecastIn, request: Request, response: Response,
                    idempotency_key: str = Header(min_length=8, max_length=128),
                    p: Principal = Depends(require(FORECAST)), s: Session = Depends(db, scope="function")) -> dict[str, Any]:  # fmt: skip
    return _submit("forecast", body, request, response, idempotency_key, p, s)


@router.post("/backtests", status_code=202)
def submit_backtest(body: ForecastIn, request: Request, response: Response,
                    idempotency_key: str = Header(min_length=8, max_length=128),
                    p: Principal = Depends(require(FORECAST)), s: Session = Depends(db, scope="function")) -> dict[str, Any]:  # fmt: skip
    """Rolling-origin comparison only: no future forecast, but every fold row is kept."""
    if body.backtest_origins < 1:
        raise ApiError(422, "validation", "a backtest needs at least one origin")
    return _submit("backtest", body, request, response, idempotency_key, p, s)


@router.get("/runs/{run_id}/folds")
def folds(run_id: str, series: str, model: str, p: Principal = Depends(require(READ)),
          s: Session = Depends(db, scope="function")) -> dict[str, Any]:  # fmt: skip
    """Raw backtest errors of one model and series."""
    run = _succeeded(s, p, run_id)
    rows = [f for f in (run.result or {}).get("folds", []) if f["series"] == series and f["model"] == model]  # fmt: skip
    if not rows:
        raise not_found("folds")
    return {"run_id": str(run.id), "series": series, "model": model, "folds": rows}


@router.get("/runs")
def list_runs(limit: int = 20, kind: str | None = None, before: str | None = None, p: Principal = Depends(require(READ)),
              s: Session = Depends(db, scope="function")) -> dict[str, Any]:  # fmt: skip
    q = (
        select(Run)
        .where(Run.tenant_id == p.tenant_id)
        .order_by(Run.created_at.desc(), Run.id.desc())
    )
    if kind:
        q = q.where(Run.kind == kind)
    if before:
        cur = repo.get_owned(s, Run, p.tenant_id, before, "run")
        q = q.where(tuple_(Run.created_at, Run.id) < tuple_(cur.created_at, cur.id))
    rows = s.scalars(q.limit(max(1, min(limit, 100)))).all()
    return {"items": [run_out(r) | {"result": None} for r in rows],
            "next_cursor": str(rows[-1].id) if len(rows) == limit else None}  # fmt: skip


@router.get("/runs/{run_id}")
def get_run(
    run_id: str, p: Principal = Depends(require(READ)), s: Session = Depends(db, scope="function")
) -> dict[str, Any]:
    return run_out(repo.get_owned(s, Run, p.tenant_id, run_id, "run"))


@router.post("/runs/{run_id}/cancel")
def cancel(
    run_id: str,
    p: Principal = Depends(require(FORECAST)),
    s: Session = Depends(db, scope="function"),
) -> dict[str, Any]:
    run = repo.get_owned(s, Run, p.tenant_id, run_id, "run")
    if run.state in TERMINAL:
        raise ApiError(409, "already_finished", f"run is {run.state}")
    # Not yet running: cancel immediately. Running: the worker observes the flag and stops.
    s.execute(update(Run).where(Run.id == run.id, Run.state.in_(["QUEUED", "INTERRUPTED"]))
              .values(state="CANCELLED", finished_at=func.now()))  # fmt: skip
    s.execute(update(Run).where(Run.id == run.id).values(cancel_requested=True))
    s.add(
        RunEvent(
            tenant_id=p.tenant_id, run_id=run.id, type="cancel", message="cancellation requested"
        )
    )
    audit(
        s,
        "run_cancel",
        "requested",
        tenant_id=p.tenant_id,
        actor_id=p.identity_id,
        object_type="run",
        object_id=run.id,
    )
    s.flush()
    s.refresh(run)
    return run_out(run)


def _events(s: Session, tenant_id: uuid.UUID, run_id: uuid.UUID, after: int) -> list[RunEvent]:
    return list(s.scalars(select(RunEvent).where(RunEvent.tenant_id == tenant_id, RunEvent.run_id == run_id,
                                                 RunEvent.id > after).order_by(RunEvent.id).limit(200)))  # fmt: skip


def _ev(e: RunEvent) -> dict[str, Any]:
    return {
        "id": e.id,
        "type": e.type,
        "message": e.message,
        "created_at": e.created_at.isoformat(),
    }


@router.get("/runs/{run_id}/events", response_model=None)
def run_events(
    run_id: str, request: Request, after: int = 0, accept: str = Header(default=""),
    last_event_id: int | None = Header(default=None), p: Principal = Depends(require(READ)),
    s: Session = Depends(db, scope="function"),
) -> dict[str, Any] | StreamingResponse:  # fmt: skip
    run = repo.get_owned(s, Run, p.tenant_id, run_id, "run")
    start = last_event_id if last_event_id is not None else after
    if "text/event-stream" not in accept:
        return {
            "run_state": run.state,
            "events": [_ev(e) for e in _events(s, p.tenant_id, run.id, start)],
        }
    token = request.cookies.get(COOKIE, "")

    def stream() -> Iterator[str]:
        # Sync generator: Starlette iterates it in the threadpool, so blocking DB reads never
        # stall the event loop. A client disconnect surfaces as a failed write and closes it.
        cursor = start
        for _ in range(
            1200
        ):  # cap ~10 min per connection; EventSource reconnects with Last-Event-ID
            with transaction(p.tenant_id) as s2:
                if not sessions.is_active(s2, token):  # revoked or expired: stop promptly
                    yield "event: revoked\ndata: {}\n\n"
                    return
                evs = _events(s2, p.tenant_id, run.id, cursor)
                state = s2.scalar(select(Run.state).where(Run.id == run.id))
            for e in evs:
                cursor = e.id
                yield f"id: {e.id}\nevent: {e.type}\ndata: {json.dumps(_ev(e))}\n\n"
            if state in TERMINAL and not evs:
                yield f"event: end\ndata: {json.dumps({'state': state})}\n\n"
                return
            time.sleep(0.5)

    return StreamingResponse(
        stream(), media_type="text/event-stream", headers={"cache-control": "no-store"}
    )


def _succeeded(s: Session, p: Principal, run_id: str) -> Run:
    run = repo.get_owned(s, Run, p.tenant_id, run_id, "run")
    if run.state != "SUCCEEDED":
        raise ApiError(409, "not_ready", f"run is {run.state}")
    return run


@router.get("/forecasts/{run_id}/points")
def points(run_id: str, series_id: uuid.UUID, model: str | None = None, p: Principal = Depends(require(READ)),
           s: Session = Depends(db, scope="function")) -> dict[str, Any]:  # fmt: skip
    run = _succeeded(s, p, run_id)
    ser = repo.get_owned(s, Series, p.tenant_id, series_id, "series")
    q = select(Forecast).where(Forecast.tenant_id == p.tenant_id, Forecast.run_id == run.id,
                               Forecast.series_id == ser.id)  # fmt: skip
    if model:
        q = q.where(Forecast.model == model)
    out: dict[str, dict[str, dict[str, Any]]] = {}
    for f in s.scalars(q.order_by(Forecast.model, Forecast.target_date, Forecast.quantile)):
        row = out.setdefault(f.model, {}).setdefault(
            f.target_date.isoformat(), {"lead": f.lead, "q": {}}
        )
        row["q"][f"{f.quantile:g}"] = round(f.value, 3)
    return {"run_id": str(run.id), "series_key": ser.key, "unit": ser.unit, "origin": run.result["origin"] if run.result else None,
            "models": {m: [{"target_date": d} | v for d, v in rows.items()] for m, rows in out.items()}}  # fmt: skip


@router.get("/runs/{run_id}/metrics")
def metrics(
    run_id: str, p: Principal = Depends(require(READ)), s: Session = Depends(db, scope="function")
) -> dict[str, Any]:
    run = _succeeded(s, p, run_id)
    keys = {x.id: x.key for x in s.scalars(select(Series).where(Series.tenant_id == p.tenant_id))}
    rows = s.scalars(
        select(RunMetric).where(RunMetric.tenant_id == p.tenant_id, RunMetric.run_id == run.id)
    )
    return {"run_id": str(run.id), "backtest_origins": (run.result or {}).get("backtest_origins"),
            "metrics": [{"series": keys.get(m.series_id) if m.series_id else None, "model": m.model,
                         "lead": m.lead, "metric": m.metric, "value": m.value, "n": m.n} for m in rows]}  # fmt: skip

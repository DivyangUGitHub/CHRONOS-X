"""Leased PostgreSQL job worker.

Claim: QUEUED/INTERRUPTED rows via FOR UPDATE SKIP LOCKED; each claim bumps a fencing token.
Heartbeat: extends the lease only while the token still matches.
Finalize: a single transaction updates the run *only if* the token matches and the run is
still RUNNING and not cancelled, then inserts results. A stale worker therefore cannot
finalize, and results never become visible without SUCCEEDED (or vice versa).
Recovery: expired leases become INTERRUPTED and are resumed, up to MAX_ATTEMPTS.
"""

import json
import logging
import os
import random
import socket
import threading
import time
import traceback
import uuid
from collections.abc import Callable
from functools import partial
from typing import Any

from prometheus_client import start_http_server
from sqlalchemy import text
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from chronos_x.core.settings import get_settings
from chronos_x.db.models import RunEvent
from chronos_x.db.session import set_tenant, transaction
from chronos_x.observability import metrics
from chronos_x.observability.tracing import setup_tracing, tracer
from chronos_x.worker.dispatch import JOBS, Cancelled

log = logging.getLogger("chronos.worker")
MAX_ATTEMPTS = 3
worker_tx = partial(transaction, role="worker")


def event(tenant_id: uuid.UUID, run_id: uuid.UUID, type_: str, message: str) -> None:
    with worker_tx(tenant_id) as s:
        s.add(RunEvent(tenant_id=tenant_id, run_id=run_id, type=type_, message=message[:2000]))


def recover_expired() -> int:
    with worker_tx() as s:
        rows = s.execute(text("""
            UPDATE runs SET state = CASE WHEN cancel_requested THEN 'CANCELLED'
                                         WHEN attempts >= :max THEN 'FAILED' ELSE 'INTERRUPTED' END,
                   finished_at = CASE WHEN cancel_requested OR attempts >= :max THEN now() END,
                   error = CASE WHEN attempts >= :max AND NOT cancel_requested
                                THEN 'lease expired on final attempt' ELSE error END,
                   lease_owner = NULL
            WHERE state = 'RUNNING' AND lease_expires_at < now()
            RETURNING id, tenant_id, state, lease_owner"""), {"max": MAX_ATTEMPTS}).all()  # fmt: skip
        for rid, tid, state, _ in rows:
            set_tenant(s, tid)
            s.add(RunEvent(tenant_id=tid, run_id=rid, type=state.lower(),
                           message=f"lease expired; run marked {state}"))  # fmt: skip
            s.flush()
    return len(rows)


def claim(worker_id: str) -> tuple[uuid.UUID, uuid.UUID, str, dict[str, Any], int, int] | None:
    lease = get_settings().lease_seconds
    with worker_tx() as s:
        row = s.execute(text("""
            UPDATE runs SET state = 'RUNNING', attempts = attempts + 1,
                   fencing_token = fencing_token + 1, lease_owner = :w,
                   lease_expires_at = now() + make_interval(secs => :lease),
                   started_at = coalesce(started_at, now())
            WHERE id = (SELECT id FROM runs WHERE state IN ('QUEUED', 'INTERRUPTED')
                        AND NOT cancel_requested ORDER BY created_at
                        FOR UPDATE SKIP LOCKED LIMIT 1)
            RETURNING id, tenant_id, kind, params, fencing_token, attempts,
                      extract(epoch FROM now() - created_at)"""),
            {"w": worker_id, "lease": lease}).first()  # fmt: skip
        if row is None:
            return None
        metrics.JOB_WAIT.labels(row[2]).observe(float(row[6]))
        set_tenant(s, row[1])
        s.add(RunEvent(tenant_id=row[1], run_id=row[0], type="running",
                       message=f"attempt {row[5]} started by {worker_id}"))  # fmt: skip
        return row[0], row[1], row[2], row[3], row[4], row[5]


def heartbeat(run_id: uuid.UUID, token: int) -> bool:
    with worker_tx() as s:
        r = s.execute(text("""UPDATE runs SET lease_expires_at = now() + make_interval(secs => :l)
                              WHERE id = :id AND fencing_token = :t AND state = 'RUNNING'"""),
                      {"id": run_id, "t": token, "l": get_settings().lease_seconds})  # fmt: skip
        return r.rowcount == 1  # type: ignore[attr-defined]


def cancel_requested(run_id: uuid.UUID) -> bool:
    with worker_tx() as s:
        return bool(
            s.execute(
                text("SELECT cancel_requested FROM runs WHERE id = :id"), {"id": run_id}
            ).scalar()
        )


def finalize(run_id: uuid.UUID, tenant_id: uuid.UUID, token: int, state: str,
             result: dict[str, Any] | None = None, rows: list[Any] | None = None,
             error: str | None = None, commit: Callable[[Session], None] | None = None,
             kind: str = "unknown") -> bool:  # fmt: skip
    with worker_tx(tenant_id) as s:
        guard = "AND NOT cancel_requested" if state == "SUCCEEDED" else ""
        r = s.execute(text(f"""UPDATE runs SET state = :st, finished_at = now(), result = CAST(:res AS jsonb),
                                  error = :err, lease_owner = NULL, lease_expires_at = NULL
                               WHERE id = :id AND fencing_token = :t AND state = 'RUNNING' {guard}"""),  # noqa: S608 - guard is a constant
                      {"st": state, "res": None if result is None else json.dumps(result),
                       "err": error, "id": run_id, "t": token})  # fmt: skip
        if r.rowcount != 1:  # type: ignore[attr-defined]
            s.rollback()
            return False
        s.add_all(rows or [])
        if commit:
            commit(s)
        s.add(RunEvent(tenant_id=tenant_id, run_id=run_id, type=state.lower(),
                       message=error or f"run {state.lower()}"))  # fmt: skip
    metrics.JOBS.labels(kind, state).inc()
    return True


def execute(worker_id: str, crash_after_progress: int | None = None) -> bool:
    """Claim and run one job. Returns False when the queue is empty."""
    claimed = claim(worker_id)
    if claimed is None:
        return False
    run_id, tenant_id, kind, params, token, _ = claimed
    lost = threading.Event()
    stop = threading.Event()

    def beat() -> None:
        interval = get_settings().lease_seconds / 3
        while not stop.wait(interval):
            try:
                alive = heartbeat(run_id, token)
            except OperationalError:  # the lease may outlive a short outage; fencing decides later
                continue
            if not alive:
                lost.set()
                return

    hb = threading.Thread(target=beat, daemon=True)
    hb.start()
    steps = 0

    def progress(msg: str) -> None:
        nonlocal steps
        steps += 1
        event(tenant_id, run_id, "progress", msg)
        if crash_after_progress is not None and steps >= crash_after_progress:
            os._exit(17)  # test hook: simulate a hard worker crash mid-run

    def check_cancel() -> None:
        if lost.is_set():
            raise Cancelled("lease lost")
        if cancel_requested(run_id):
            raise Cancelled("cancel requested")

    try:
        with (
            tracer.start_as_current_span(f"job {kind}", attributes={"run.id": str(run_id)}),
            metrics.JOB_SECONDS.labels(kind).time(),
            worker_tx(tenant_id) as s,
        ):
            out = JOBS[kind](s, run_id, tenant_id, params, progress, check_cancel)
        if not finalize(
            run_id,
            tenant_id,
            token,
            "SUCCEEDED",
            kind=kind,
            result=out.result,
            rows=out.rows,
            commit=out.commit,
        ):
            if cancel_requested(run_id):
                finalize(
                    run_id,
                    tenant_id,
                    token,
                    "CANCELLED",
                    kind=kind,
                    error="cancelled before commit",
                )
            else:
                log.warning("run %s: lost lease before commit; results discarded", run_id)
    except Cancelled as e:
        if not lost.is_set():
            finalize(run_id, tenant_id, token, "CANCELLED", kind=kind, error=str(e))
    except Exception as e:  # job failure is recorded, never left RUNNING
        log.error("run %s failed: %s", run_id, traceback.format_exc(limit=3))
        finalize(run_id, tenant_id, token, "FAILED", kind=kind, error=f"{type(e).__name__}: {e}")
    finally:
        stop.set()
    return True


def main(once: bool = False, crash_after_progress: int | None = None) -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    setup_tracing("chronos-worker")
    if port := get_settings().worker_metrics_port:
        try:
            start_http_server(port, addr="127.0.0.1")
        except OSError:  # a second worker on this host keeps working without its own endpoint
            log.warning("metrics port %s is taken; this worker is not scraped", port)
    for kind in JOBS:  # start at zero: Prometheus cannot count the first event of a new series
        metrics.JOBS.labels(kind, "FAILED")
    worker_id = f"{socket.gethostname()}-{os.getpid()}"
    log.info("worker %s started", worker_id)
    while True:
        try:
            recover_expired()
            busy = execute(worker_id, crash_after_progress)
        except OperationalError as e:
            if once:
                raise
            log.warning("database unavailable, retrying: %s", type(e.orig).__name__)
            time.sleep(random.uniform(2, 6))  # noqa: S311 - jitter so workers do not return together
            continue
        if once and not busy:
            return
        if not busy:
            time.sleep(1.0)

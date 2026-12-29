# Architecture

One Python package, one web client, one PostgreSQL database. The API and the worker run the same code with
different database roles; everything else is optional.

```mermaid
flowchart LR
  B[Browser<br/>React client] -->|same origin, cookie + CSRF| A[API<br/>FastAPI]
  A -->|role chronos_app, row security| P[(PostgreSQL<br/>ledger, jobs, registry, audit)]
  W[Worker<br/>forecasts, training, monitoring, solver] -->|role chronos_worker| P
  A --> F[/data: raw files/]
  W --> F2[/data: signed model bundles/]
  W -.mirror.-> M[(MLflow, local SQLite)]
  K[Kafka-compatible broker<br/>streaming profile] -.-> C[Stream consumer] -.->|role chronos_worker| P
  A & W -.-> O[Prometheus, Grafana, Jaeger<br/>observability profile]
```

## From a report to a decision

1. A demand report arrives as a file, an API event or a broker message. It is validated and appended as a
   revision. Nothing is ever updated, so yesterday's knowledge can always be rebuilt.
2. A snapshot freezes what was visible at a cutoff and stores a digest of the exact rows.
3. A forecast job is queued. A worker leases it, backtests each model on earlier cutoffs, calibrates intervals
   with errors that had matured by then, and forecasts forward.
4. The decision lab turns the predictive distribution and two costs into a quantity. With several sites and
   one kitchen it solves an integer programme over joint demand paths.
5. In the simulation the clock advances, hidden demand is revealed, and plans get a realised loss.
6. Monitoring joins the champion's past forecasts to matured reports. Signals can start a challenger, which
   shadows the champion and needs a second person's approval to replace it.

## Boundaries

| Part | Owns | Must not |
|---|---|---|
| `ingestion/` | parsing, validation, revision semantics | know about users or HTTP |
| `chronos/` | models, calibration, backtests | open a database session |
| `janus/` | monitoring, state machine, promotion rules | promote without an approval row |
| `oracle/` | costs, allocation, experiments | use simulated truth for anything but scoring |
| `api/` | authentication, authorisation, input limits | run model code |
| `worker/` | leases, fencing, atomic results | accept interactive sign-in |

## Guarantees and where they come from

- **No lookahead.** Every read goes through `latest_as_of(ledger, cutoff)`. Covariates carry publication times.
- **One logical job per request.** Idempotency keys are unique per tenant, person and operation.
- **One writer per job.** Each lease increments a fencing token; results and their side effects commit in the
  transaction that checks it, so a worker that lost its lease can write nothing.
- **Tenant isolation.** Queries are scoped, and forced row-level security denies anything they miss.
- **A model is a bundle.** Weights, history, features and calibration are signed together and swapped together.

## Decisions

[ADR 1: jobs in PostgreSQL](adr/0001-jobs-in-postgresql.md) ·
[ADR 2: append-only ledger](adr/0002-append-only-ledger.md) ·
[ADR 3: PostgreSQL is the registry of record](adr/0003-registry-of-record.md) ·
[ADR 4: signed safetensors bundles](adr/0004-signed-bundles.md) ·
[ADR 5: row-level security with two runtime roles](adr/0005-row-level-security.md)

## Known limits

- Rate limits live in the API process. Two API replicas would each allow the full rate.
- One worker runs one job at a time. More workers can be started; the queue is safe for that.
- Raw files and bundles are on local disk. Several hosts would need shared or object storage.
- The compose file is for one machine. There is no production deployment and none is claimed.

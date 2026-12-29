# Data dictionary

Built from `src/chronos_x/db/models.py`. All instants are UTC (`timestamptz`); `period` and `target_date` are local
business dates. Every table with `tenant_id` has forced row-level security. Money is an integer number of minor
units. PK marks the primary key, FK a foreign key; keys that include `tenant_id` stop references across workspaces.
The import file columns are described in [event.schema.json](../contracts/event.schema.json) and
[dataset.schema.json](../contracts/dataset.schema.json).

## Access

### tenants

Workspaces. `limits` overrides configs/limits.yaml up to its ceiling.

| Column | Type | Rules | Meaning |
|---|---|---|---|
| id | UUID | PK |  |
| slug | VARCHAR(64) | required |  |
| name | VARCHAR(200) | required |  |
| sim_date | DATE |  | Simulated business date. Plans are made on the evening of sim_date for sim_date + 1. |
| simulation | BOOLEAN | required |  |
| limits | JSONB | required | Per-tenant overrides of configs/limits.yaml, editable by the tenant administrator. |
| created_at | TIMESTAMPTZ | required |  |

### identities

People and the stream service identity. No tenant column; readable only for members of the current tenant.

| Column | Type | Rules | Meaning |
|---|---|---|---|
| id | UUID | PK |  |
| email | VARCHAR(254) | required |  |
| display_name | VARCHAR(200) | required |  |
| password_hash | TEXT | required | Deferred: the API role has no SELECT grant on this column; see auth_identity() in migration 003. |
| created_at | TIMESTAMPTZ | required |  |

### memberships

One role per person and tenant, minus individually revoked permissions.

| Column | Type | Rules | Meaning |
|---|---|---|---|
| tenant_id | UUID | PK; FK tenants.id |  |
| identity_id | UUID | PK; FK identities.id |  |
| role | VARCHAR(32) | required |  |
| revoked | JSONB | required | Permissions removed from the role default for this member (e.g. a revoked export right). |

### sessions

Server-side sessions. `id` is the SHA-256 of the cookie token.

| Column | Type | Rules | Meaning |
|---|---|---|---|
| id | VARCHAR(64) | PK | sha256 of the cookie token |
| identity_id | UUID | FK identities.id; required |  |
| tenant_id | UUID | FK tenants.id; required |  |
| csrf_token | VARCHAR(64) | required |  |
| created_at | TIMESTAMPTZ | required |  |
| last_seen_at | TIMESTAMPTZ | required |  |
| expires_at | TIMESTAMPTZ | required |  |
| revoked_at | TIMESTAMPTZ |  |  |
| confirmed_at | TIMESTAMPTZ | required |  |

### approvals

Promotion requests bound to one artifact and evidence digest, with an expiry.

| Column | Type | Rules | Meaning |
|---|---|---|---|
| id | UUID | PK |  |
| tenant_id | UUID | FK model_versions.tenant_id, tenants.id; required |  |
| version_id | UUID | FK model_versions.id; required |  |
| artifact_digest | VARCHAR(64) | required |  |
| evidence_digest | VARCHAR(64) | required |  |
| protocol_digest | VARCHAR(64) | required |  |
| requested_by | UUID | FK identities.id; required |  |
| expires_at | TIMESTAMPTZ | required |  |
| decision | VARCHAR(16) | required |  |
| decided_by | UUID | FK identities.id |  |
| decided_at | TIMESTAMPTZ |  |  |
| reason | TEXT |  |  |
| created_at | TIMESTAMPTZ | required |  |

### audit_events

Append-only trail. Never contains row values or credentials.

| Column | Type | Rules | Meaning |
|---|---|---|---|
| id | BIGINT | PK |  |
| tenant_id | UUID | FK tenants.id |  |
| actor_id | UUID | FK identities.id |  |
| action | VARCHAR(64) | required |  |
| object_type | VARCHAR(64) |  |  |
| object_id | VARCHAR(64) |  |  |
| outcome | VARCHAR(16) | required |  |
| detail | JSONB | required |  |
| created_at | TIMESTAMPTZ | required |  |

## Data

### series

One demand series: a site with a unit, an IANA zone and a region.

| Column | Type | Rules | Meaning |
|---|---|---|---|
| id | UUID | PK |  |
| tenant_id | UUID | FK tenants.id; required |  |
| key | VARCHAR(128) | required |  |
| unit | VARCHAR(32) | required |  |
| timezone | VARCHAR(64) | required |  |
| dimensions | JSONB | required |  |
| created_at | TIMESTAMPTZ | required |  |

### imports

Every received file or stream batch, accepted or not, with the digest of its raw bytes.

| Column | Type | Rules | Meaning |
|---|---|---|---|
| id | UUID | PK |  |
| tenant_id | UUID | FK tenants.id; required |  |
| filename | VARCHAR(255) | required |  |
| raw_key | VARCHAR(128) | required |  |
| sha256 | VARCHAR(64) | required |  |
| size_bytes | BIGINT | required |  |
| kind | VARCHAR(16) | required |  |
| mode | VARCHAR(16) | required | retrospective or live |
| received_at | TIMESTAMPTZ |  | Receipt instant applied to every live row; NULL for retrospective imports. |
| status | VARCHAR(16) | required | accepted or partial or rejected |
| rows_total | INTEGER | required |  |
| rows_accepted | INTEGER | required |  |
| rows_rejected | INTEGER | required |  |
| rows_duplicate | INTEGER | required |  |
| created_by | UUID | FK identities.id; required |  |
| created_at | TIMESTAMPTZ | required |  |
| raw_deleted_at | TIMESTAMPTZ |  | retention removed the raw bytes |
| mapping | JSONB |  | Contract column -> column in the file, as approved by the uploader. Replay needs it. |

### observations

The revision ledger. A row is never updated; `value` NULL retracts the period.

| Column | Type | Rules | Meaning |
|---|---|---|---|
| id | BIGINT | PK |  |
| tenant_id | UUID | FK imports.tenant_id, series.tenant_id, tenants.id; required |  |
| series_id | UUID | FK series.id; required |  |
| period | DATE | required |  |
| revision | INTEGER | required |  |
| value | FLOAT |  |  |
| censored | BOOLEAN | required |  |
| event_id | VARCHAR(128) | required |  |
| source | VARCHAR(64) | required |  |
| event_at | TIMESTAMPTZ | required |  |
| available_at | TIMESTAMPTZ | required |  |
| received_at | TIMESTAMPTZ | required |  |
| visible_at | TIMESTAMPTZ | required |  |
| payload_digest | VARCHAR(64) | required |  |
| import_id | UUID | FK imports.id |  |

### quality_issues

Reasons for rejected rows and warnings about accepted ones.

| Column | Type | Rules | Meaning |
|---|---|---|---|
| id | BIGINT | PK |  |
| tenant_id | UUID | FK imports.tenant_id, tenants.id; required |  |
| import_id | UUID | FK imports.id; required |  |
| severity | VARCHAR(16) | required | error rows are quarantined |
| code | VARCHAR(48) | required |  |
| message | TEXT | required |  |
| series_key | VARCHAR(128) |  |  |
| period | DATE |  |  |
| row_number | INTEGER |  |  |
| raw | JSONB |  |  |

### covariates

Known-future inputs by publication time, so a later weather forecast cannot leak backwards.

| Column | Type | Rules | Meaning |
|---|---|---|---|
| id | BIGINT | PK |  |
| tenant_id | UUID | FK imports.tenant_id, series.tenant_id; required |  |
| series_id | UUID | FK series.id; required |  |
| name | VARCHAR(48) | required |  |
| target_date | DATE | required |  |
| value | FLOAT | required |  |
| visible_at | TIMESTAMPTZ | required |  |
| import_id | UUID | FK imports.id |  |

### snapshots

A frozen cutoff with a digest of its content.

| Column | Type | Rules | Meaning |
|---|---|---|---|
| id | UUID | PK |  |
| tenant_id | UUID | FK tenants.id; required |  |
| cutoff | TIMESTAMPTZ | required |  |
| digest | VARCHAR(64) | required |  |
| row_count | INTEGER | required |  |
| created_by | UUID | FK identities.id; required |  |
| created_at | TIMESTAMPTZ | required |  |

### snapshot_rows

Exact ledger rows that belong to a snapshot.

| Column | Type | Rules | Meaning |
|---|---|---|---|
| snapshot_id | UUID | PK; FK snapshots.id |  |
| observation_id | BIGINT | PK; FK observations.id |  |
| tenant_id | UUID | FK snapshots.tenant_id; required |  |

### stream_offsets

Next broker offset per partition, committed with the events it covers.

| Column | Type | Rules | Meaning |
|---|---|---|---|
| tenant_id | UUID | PK; FK tenants.id |  |
| topic | VARCHAR(128) | PK |  |
| partition | INTEGER | PK |  |
| next_offset | BIGINT | required |  |
| updated_at | TIMESTAMPTZ | required |  |

### sim_truth

SIMULATION ONLY: hidden latent demand. The runtime API role reads it for simulated outcomes only; models never receive it.

| Column | Type | Rules | Meaning |
|---|---|---|---|
| tenant_id | UUID | FK series.tenant_id; required |  |
| series_id | UUID | PK; FK series.id |  |
| period | DATE | PK |  |
| latent_demand | INTEGER | required |  |

## Jobs and results

### runs

Durable jobs: parameters, idempotency key, lease, fencing token, result.

| Column | Type | Rules | Meaning |
|---|---|---|---|
| id | UUID | PK |  |
| tenant_id | UUID | FK tenants.id; required |  |
| kind | VARCHAR(32) | required |  |
| state | VARCHAR(16) | required |  |
| params | JSONB | required |  |
| idempotency_key | VARCHAR(128) | required |  |
| request_digest | VARCHAR(64) | required |  |
| created_by | UUID | FK identities.id; required |  |
| created_at | TIMESTAMPTZ | required |  |
| started_at | TIMESTAMPTZ |  |  |
| finished_at | TIMESTAMPTZ |  |  |
| attempts | INTEGER | required |  |
| lease_owner | VARCHAR(64) |  |  |
| lease_expires_at | TIMESTAMPTZ |  |  |
| fencing_token | INTEGER | required |  |
| cancel_requested | BOOLEAN | required |  |
| error | TEXT |  |  |
| result | JSONB |  |  |

### run_events

Ordered progress messages, replayed by the SSE endpoint.

| Column | Type | Rules | Meaning |
|---|---|---|---|
| id | BIGINT | PK |  |
| tenant_id | UUID | FK runs.tenant_id; required |  |
| run_id | UUID | FK runs.id; required |  |
| type | VARCHAR(32) | required |  |
| message | TEXT | required |  |
| created_at | TIMESTAMPTZ | required |  |

### run_metrics

Backtest metrics per model, series and lead. NULL means undefined, never zero.

| Column | Type | Rules | Meaning |
|---|---|---|---|
| id | BIGINT | PK |  |
| tenant_id | UUID | FK runs.tenant_id; required |  |
| run_id | UUID | FK runs.id; required |  |
| series_id | UUID |  |  |
| model | VARCHAR(48) | required |  |
| lead | INTEGER |  |  |
| metric | VARCHAR(32) | required |  |
| value | FLOAT |  | NULL = undefined (e.g. zero denominator) |
| n | INTEGER | required |  |

### forecasts

One row per run, series, model, target date and quantile.

| Column | Type | Rules | Meaning |
|---|---|---|---|
| tenant_id | UUID | FK runs.tenant_id, series.tenant_id; required |  |
| run_id | UUID | PK; FK runs.id |  |
| series_id | UUID | PK; FK series.id |  |
| model | VARCHAR(48) | PK |  |
| target_date | DATE | PK |  |
| quantile | FLOAT | PK |  |
| lead | INTEGER | required |  |
| value | FLOAT | required |  |

### export_requests

Short-lived download permission, checked again at download.

| Column | Type | Rules | Meaning |
|---|---|---|---|
| id | UUID | PK |  |
| tenant_id | UUID | FK runs.tenant_id, tenants.id; required |  |
| kind | VARCHAR(24) | required |  |
| run_id | UUID | FK runs.id; required |  |
| created_by | UUID | FK identities.id; required |  |
| expires_at | TIMESTAMPTZ | required |  |
| created_at | TIMESTAMPTZ | required |  |

## Models

### model_versions

Registered bundles with digests, evidence and state.

| Column | Type | Rules | Meaning |
|---|---|---|---|
| id | UUID | PK |  |
| tenant_id | UUID | FK runs.tenant_id, snapshots.tenant_id, tenants.id; required |  |
| number | INTEGER | required |  |
| model | VARCHAR(48) | required |  |
| strategy | VARCHAR(32) | required |  |
| state | VARCHAR(16) | required |  |
| artifact_key | VARCHAR(160) | required |  |
| artifact_digest | VARCHAR(64) | required |  |
| snapshot_id | UUID | FK snapshots.id; required |  |
| run_id | UUID | FK runs.id; required |  |
| trained_through | DATE | required |  |
| evidence | JSONB |  |  |
| evidence_digest | VARCHAR(64) |  |  |
| mlflow_run_id | VARCHAR(64) |  |  |
| created_by | UUID | FK identities.id; required |  |
| created_at | TIMESTAMPTZ | required |  |

### model_aliases

The champion pointer and the version it replaced.

| Column | Type | Rules | Meaning |
|---|---|---|---|
| tenant_id | UUID | PK; FK model_versions.tenant_id, tenants.id |  |
| alias | VARCHAR(32) | PK |  |
| version_id | UUID | FK model_versions.id; required |  |
| previous_id | UUID | FK model_versions.id |  |
| updated_at | TIMESTAMPTZ | required |  |

### janus_state

Current adaptation state per tenant.

| Column | Type | Rules | Meaning |
|---|---|---|---|
| tenant_id | UUID | PK; FK tenants.id |  |
| state | VARCHAR(16) | required |  |
| paused_from | VARCHAR(16) |  |  |
| monitored_through | DATE |  |  |
| cooldown_until | DATE |  |  |
| retrains_used | INTEGER | required |  |
| updated_at | TIMESTAMPTZ | required |  |

### janus_transitions

History of state changes with reason and actor.

| Column | Type | Rules | Meaning |
|---|---|---|---|
| id | BIGINT | PK |  |
| tenant_id | UUID | FK tenants.id; required |  |
| from_state | VARCHAR(16) | required |  |
| to_state | VARCHAR(16) | required |  |
| reason | TEXT | required |  |
| actor | VARCHAR(64) | required | role name, or "system" |
| actor_id | UUID | FK identities.id |  |
| created_at | TIMESTAMPTZ | required |  |

### drift_events

Deduplicated detector signals.

| Column | Type | Rules | Meaning |
|---|---|---|---|
| id | BIGINT | PK |  |
| tenant_id | UUID | FK model_versions.tenant_id, series.tenant_id; required |  |
| version_id | UUID | FK model_versions.id; required |  |
| series_id | UUID | FK series.id |  |
| detector | VARCHAR(32) | required |  |
| kind | VARCHAR(24) | required | residual or input or calibration or quality |
| period | DATE | required |  |
| statistic | FLOAT | required |  |
| threshold | FLOAT | required |  |
| detail | JSONB | required |  |
| created_at | TIMESTAMPTZ | required |  |

### metric_windows

Weekly matured error and coverage of the champion.

| Column | Type | Rules | Meaning |
|---|---|---|---|
| tenant_id | UUID | FK model_versions.tenant_id, series.tenant_id; required |  |
| version_id | UUID | PK; FK model_versions.id |  |
| series_id | UUID | PK; FK series.id |  |
| week_ending | DATE | PK |  |
| n | INTEGER | required |  |
| mae | FLOAT |  |  |
| mase | FLOAT |  |  |
| coverage_80 | FLOAT |  |  |
| missing | INTEGER | required |  |

## Decisions

### plans

Committed preparation quantities with the costs and explanation used, and the simulated outcome.

| Column | Type | Rules | Meaning |
|---|---|---|---|
| id | UUID | PK |  |
| tenant_id | UUID | FK runs.tenant_id, series.tenant_id, tenants.id; required |  |
| run_id | UUID | FK runs.id; required |  |
| series_id | UUID | FK series.id; required |  |
| model | VARCHAR(48) | required |  |
| target_date | DATE | required |  |
| shortage_cost | INTEGER | required | minor currency units per portion |
| excess_cost | INTEGER | required |  |
| capacity | INTEGER |  |  |
| critical_ratio | FLOAT | required |  |
| recommended_qty | INTEGER | required |  |
| chosen_qty | INTEGER | required |  |
| expected_loss | FLOAT | required |  |
| explain | JSONB | required |  |
| created_by | UUID | FK identities.id; required |  |
| created_at | TIMESTAMPTZ | required |  |
| realized_demand | INTEGER |  |  |
| waste | INTEGER |  |  |
| shortage | INTEGER |  |  |
| realized_loss | INTEGER |  |  |
| realized_at | TIMESTAMPTZ |  |  |

### scenarios

Saved what-if allocations.

| Column | Type | Rules | Meaning |
|---|---|---|---|
| id | UUID | PK |  |
| tenant_id | UUID | FK runs.tenant_id, tenants.id; required |  |
| run_id | UUID | FK runs.id; required |  |
| request | JSONB | required |  |
| result | JSONB | required |  |
| created_by | UUID | FK identities.id; required |  |
| created_at | TIMESTAMPTZ | required |  |

# HTTP API

The machine-readable contract is [contracts/openapi.json](../contracts/openapi.json). A test fails when the code and
that file differ; regenerate it with `chronos contracts`. The table and the examples below were produced from the
contract and from a real test run, with ids and long lists shortened.

## Rules that apply everywhere

- **Session**: `POST /api/v1/sessions` sets an HttpOnly cookie. There are no bearer tokens.
- **CSRF**: every changing request sends the `csrf_token` from `/me` in the `X-CSRF-Token` header.
- **Workspace**: it comes from the session. No request body or query carries a tenant id, and another workspace's id
  answers `404`, the same as an unknown id.
- **Jobs**: forecasts, backtests, training and similar calls return `202` with a run in state `QUEUED`. Send
  `Idempotency-Key`; the same key and body return the same run, a different body returns `409`.
- **Time**: instants are UTC. The simulated workspaces have their own clock (`sim_date`).
- **Errors**: always `{"error": {code, message, field_errors, retryable, trace_id}}`. Codes you should expect:
  `unauthenticated` 401, `forbidden` and `csrf` 403, `step_up_required` 403 (repeat the password at
  `/sessions/confirm`, then retry), `not_found` 404, `idempotency_conflict` 409, `validation` 422, rate and quota
  limits 429, `storage_unavailable` 503.

## Endpoints

| Method | Path | Purpose |
|---|---|---|
| POST | `/api/v1/sessions` | Login |
| POST | `/api/v1/sessions/confirm` | Local identities repeat the password. Organization identities sign in again instead. |
| GET | `/api/v1/sessions/options` | Options |
| GET | `/api/v1/sessions/oidc/start` | Oidc Start |
| GET | `/api/v1/sessions/oidc/callback` | Oidc Callback |
| POST | `/api/v1/sessions/logout` | Logout |
| GET | `/api/v1/me` | Me |
| POST | `/api/v1/imports` | `mapping` names the file's column for every contract column, or null for its documented default. It is stored with the import. |
| GET | `/api/v1/imports` | List Imports |
| POST | `/api/v1/imports/preview` | Columns, five rows and a suggested mapping. The file is not stored. |
| POST | `/api/v1/imports/sample` | Import this workspace's generated SYNTHETIC file through the same validation path. |
| POST | `/api/v1/events/batch` | Live revision events. Receipt is the workspace clock, so nothing appears in earlier cutoffs. |
| POST | `/api/v1/replays` | Re-parse every stored raw file, shuffle the events and compare with a database snapshot. |
| GET | `/api/v1/imports/{import_id}/issues` | Issues |
| GET | `/api/v1/series` | List Series |
| GET | `/api/v1/series/{series_id}/history` | History |
| GET | `/api/v1/series/{series_id}/profile` | Aggregate as-of EDA (no raw rows): coverage, weekday profile and autocorrelation. |
| GET | `/api/v1/series/{series_id}/diagnostics` | STL, ACF/PACF, unit-root tests, calendar heatmaps. Needs raw access: components reveal rows. |
| POST | `/api/v1/snapshots` | Create Snapshot |
| GET | `/api/v1/snapshots/{snapshot_id}` | Get Snapshot |
| GET | `/api/v1/snapshots/{snapshot_id}/lineage` | Lineage |
| POST | `/api/v1/forecasts` | Submit Forecast |
| POST | `/api/v1/backtests` | Rolling-origin comparison only: no future forecast, but every fold row is kept. |
| GET | `/api/v1/runs/{run_id}/folds` | Raw backtest errors of one model and series. |
| GET | `/api/v1/runs` | List Runs |
| GET | `/api/v1/runs/{run_id}` | Get Run |
| POST | `/api/v1/runs/{run_id}/cancel` | Cancel |
| GET | `/api/v1/runs/{run_id}/events` | Run Events |
| GET | `/api/v1/forecasts/{run_id}/points` | Points |
| GET | `/api/v1/runs/{run_id}/metrics` | Metrics |
| POST | `/api/v1/plans/preview` | What-if analysis: nothing is persisted. |
| GET | `/api/v1/plans` | List Plans |
| POST | `/api/v1/plans` | Create Plan |
| GET | `/api/v1/plans/{plan_id}/explain` | Explain |
| POST | `/api/v1/simulation/advance` | Advance |
| GET | `/api/v1/scenarios` | Scenarios |
| POST | `/api/v1/scenarios` | What-if allocation across all sites of a run, on joint demand paths. |
| GET | `/api/v1/forecasts/{run_id}/hierarchy` | Run Hierarchy |
| POST | `/api/v1/policy-comparisons` | Policies |
| POST | `/api/v1/experiments` | Experiments |
| GET | `/api/v1/experiments/{run_id}/results` | Experiment Results |
| POST | `/api/v1/outcomes` | Record demand for a plan whose day has passed. Simulated plans mature with the clock instead. |
| POST | `/api/v1/training` | Train and register a candidate without shadow evidence; it cannot be proposed as it is. |
| POST | `/api/v1/challengers` | Train on data ending before the shadow window and compare with the champion inside it. |
| GET | `/api/v1/models` | List Models |
| POST | `/api/v1/models/{version_id}/propose` | Propose |
| POST | `/api/v1/approvals` | The reviewer echoes the digests they reviewed; anything that changed since is refused. |
| POST | `/api/v1/models/{version_id}/rollback` | Rollback |
| POST | `/api/v1/monitoring` | Join the champion's as-of forecasts to matured labels and update the adaptation state. |
| GET | `/api/v1/drift` | Drift |
| POST | `/api/v1/adaptation/{action}` | Adaptation |
| POST | `/api/v1/exports` | Create Export |
| GET | `/api/v1/exports/{export_id}/download` | Permission is checked again here, so a right revoked after the request denies the bytes. |
| GET | `/api/v1/audit` | Audit Trail |
| GET | `/api/v1/audit/integrity` | Recompute this tenant's digest and compare it with the newest signed checkpoint. |
| GET | `/api/v1/members` | Members |
| PATCH | `/api/v1/members/{identity_id}` | Change Member |
| GET | `/api/v1/settings` | Workspace Settings |
| PUT | `/api/v1/settings/limits` | Change Limits |

## Examples

**Who am I**

```http
GET /api/v1/me
```

`200`

```json
{
 "email": "analyst@northwind.demo",
 "display_name": "Northwind Hotels analyst",
 "role": "analyst",
 "permissions": [
  "decide",
  "…"
 ],
 "csrf_token": "…",
 "workspace": {
  "slug": "northwind",
  "name": "Northwind Hotels",
  "simulation": true,
  "sim_date": "2026-03-27",
  "cutoff": "2026-03-27T20:00:00Z"
 }
}
```

**Append live events**

```http
POST /api/v1/events/batch

{"events": [{"event_id": "e17", "series_id": "hotel-07", "period": "2025-04-05", "event_at": "2025-04-05T05:30:00Z", "available_at": "2025-04-05T06:00:00Z", "revision": 1, "target": 100, "unit": "portions", "censored": false, "source": "demo"}]}
```

`201`

```json
{
 "id": "5180f982-6785-4d66-a162-57589c0e3d48",
 "filename": "events.json",
 "status": "accepted",
 "mode": "live",
 "kind": "events",
 "sha256": "0ed8aa82f887…",
 "size_bytes": 233,
 "rows_total": 1,
 "rows_accepted": 1,
 "rows_rejected": 0,
 "rows_duplicate": 0,
 "created_at": "2026-12-26T15:50:55.242043Z"
}
```

**Rejected: same event id, different body** The batch is stored with status `rejected` and a reason.

```http
POST /api/v1/events/batch

{"events": [{"event_id": "e17", "series_id": "hotel-07", "period": "2025-04-05", "event_at": "2025-04-05T05:30:00Z", "available_at": "2025-04-05T06:00:00Z", "revision": 1, "target": 130, "unit": "portions", "censored": false, "source": "demo"}]}
```

`201`

```json
{
 "id": "ffd0031b-b29c-4aa5-8928-34bb95317440",
 "filename": "events.json",
 "status": "rejected",
 "mode": "live",
 "kind": "events",
 "sha256": "8a212df25098…",
 "size_bytes": 233,
 "rows_total": 1,
 "rows_accepted": 0,
 "rows_rejected": 1,
 "rows_duplicate": 0,
 "created_at": "2026-12-26T15:50:55.576180Z"
}
```

**Freeze a snapshot**

```http
POST /api/v1/snapshots

{}
```

`201`

```json
{
 "id": "fc359634-8714-48b3-be82-2262550bfd7f",
 "cutoff": "2026-03-27T20:00:00Z",
 "digest": "26dab8b3d2af…",
 "row_count": 1145,
 "created_at": "2026-12-26T15:50:55.779193Z"
}
```

**Rejected: cutoff after the workspace clock**

```http
POST /api/v1/snapshots

{"as_of": "2030-01-01T00:00:00Z"}
```

`422`

```json
{
 "error": {
  "code": "future_cutoff",
  "message": "as_of is after the workspace clock",
  "field_errors": {
   "as_of": "must be <= 2026-03-27T20:00:00+00:00"
  },
  "retryable": false,
  "trace_id": "702b25b4722840a782d8e694dbe7b5fe"
 }
}
```

**Submit a forecast**

```http
POST /api/v1/forecasts
idempotency-key: example-0001

{"snapshot_id": "fc359634-8714-48b3-be82-2262550bfd7f", "series_ids": ["c73ea2fb-70fa-4501-8206-888861de908d"], "horizon_days": 7, "backtest_origins": 2, "models": ["seasonal_naive"], "seed": 42}
```

`202`

```json
{
 "id": "f51d758b-3006-4e78-94e7-039255a4870d",
 "kind": "forecast",
 "state": "QUEUED",
 "params": {
  "snapshot_id": "fc359634-8714-48b3-be82-2262550bfd7f",
  "series_ids": [
   "c73ea2fb-70fa-4501-8206-888861de908d"
  ],
  "horizon_days": 7,
  "quantiles": [
   0.05,
   "…"
  ],
  "models": [
   "seasonal_naive"
  ],
  "ensembles": false,
  "champion": false,
  "budget": "local",
  "backtest_origins": 2,
  "window_days": null,
  "seed": 42
 },
 "created_at": "2026-12-26T15:50:56.882886Z",
 "started_at": null,
 "finished_at": null,
 "attempts": 0,
 "error": null,
 "result": null,
 "cancel_requested": false,
 "status_url": "/api/v1/runs/f51d758b-3006-4e78-94e7-039255a4870d"
}
```

**Rejected: same key, changed body**

```http
POST /api/v1/forecasts
idempotency-key: example-0001

{"snapshot_id": "fc359634-8714-48b3-be82-2262550bfd7f", "series_ids": ["c73ea2fb-70fa-4501-8206-888861de908d"], "horizon_days": 7, "backtest_origins": 2, "models": ["seasonal_naive"], "seed": 43}
```

`409`

```json
{
 "error": {
  "code": "idempotency_conflict",
  "message": "this Idempotency-Key was used with a different request",
  "field_errors": {},
  "retryable": false,
  "trace_id": "92c8cf65217542409a1002c408c28324"
 }
}
```

**Rejected: role without the permission**

```http
POST /api/v1/forecasts
idempotency-key: example-0002

{"snapshot_id": "fc359634-8714-48b3-be82-2262550bfd7f", "series_ids": ["c73ea2fb-70fa-4501-8206-888861de908d"], "horizon_days": 7, "backtest_origins": 2, "models": ["seasonal_naive"], "seed": 42}
```

`403`

```json
{
 "error": {
  "code": "forbidden",
  "message": "role 'viewer' may not forecast",
  "field_errors": {},
  "retryable": false,
  "trace_id": "4e263af76d86481c85e6609c232b9143"
 }
}
```

**Read a run**

```http
GET /api/v1/runs/{id}
```

`200`

```json
{
 "id": "f51d758b-3006-4e78-94e7-039255a4870d",
 "kind": "forecast",
 "state": "SUCCEEDED",
 "params": {
  "seed": 42,
  "budget": "local",
  "models": [
   "seasonal_naive"
  ],
  "champion": false,
  "ensembles": false,
  "quantiles": [
   0.05,
   "…"
  ],
  "series_ids": [
   "c73ea2fb-70fa-4501-8206-888861de908d"
  ],
  "snapshot_id": "fc359634-8714-48b3-be82-2262550bfd7f",
  "window_days": null,
  "horizon_days": 7,
  "backtest_origins": 2
 },
 "created_at": "2026-12-26T15:50:56.882886Z",
 "started_at": "2026-12-26T15:50:57.449380Z",
 "finished_at": "2026-12-26T15:50:57.800040Z",
 "attempts": 1,
 "error": null,
 "result": {
  "seed": 42,
  "notes": [],
  "models": {
   "seasonal_naive": {
    "n": 12,
    "mae": 18.8964,
    "wis": 10.1088,
    "bias": -3.6036,
    "mase": 0.9533,
    "rmse": 22.2456,
    "wape": 0.1754,
    "pinball": 5.0544,
    "width_80": 60.1813,
    "width_90": 90.797,
    "coverage_80": 0.75,
    "coverage_90": 1.0
   },
   "seasonal_naive+cqr": {
    "n": 12,
    "mae": 18.8964,
    "wis": 10.1088,
    "bias": -3.6036,
    "mase": 0.9533,
    "rmse": 22.2456,
    "wape": 0.1754,
    "pinball": 5.0544,
    "width_80": 60.1813,
    "width_90": 90.797,
    "coverage_80": 0.75,
    "coverage_90": 1.0
   }
  },
  "origin": "2026-03-27",
  "series": {
   "hotel-02": {
    "last_observed": "2026-03-26",
    "seasonal_naive": {
     "n": 12,
     "mae": 18.8964,
     "wis": 10.1088,
     "excluded": 2,
     "coverage_80": 0.75
    },
    "backtest_seconds": 0.11,
    "seasonal_naive+cqr": {
     "n": 12,
     "mae": 18.8964,
     "wis": 10.1088,
     "excluded": 2,
     "coverage_80": 0.75
    }
   }
  },
  "failures": [],
  "quantiles": [
   0.05,
   "…"
  ],
  "horizon_days": 7,
  "feature_version": "2",
  "snapshot_digest": "26dab8b3d2af…",
  "backtest_origins": [
   "2026-03-11",
   "…"
  ],
  "ensemble_weights": {}
 },
 "cancel_requested": false,
 "status_url": "/api/v1/runs/f51d758b-3006-4e78-94e7-039255a4870d"
}
```

**Rejected: another workspace's run** The answer is the same as for an unknown id.

```http
GET /api/v1/runs/{id}
```

`404`

```json
{
 "error": {
  "code": "not_found",
  "message": "run not found",
  "field_errors": {},
  "retryable": false,
  "trace_id": "0f693c9390c145cf8118fb5535583c7d"
 }
}
```

**Read quantiles**

```http
GET /api/v1/forecasts/{id}/points?series_id={id}
```

`200`

```json
{
 "run_id": "f51d758b-3006-4e78-94e7-039255a4870d",
 "series_key": "hotel-02",
 "unit": "portions",
 "origin": "2026-03-27",
 "models": {
  "seasonal_naive": [
   {
    "target_date": "2026-03-28",
    "lead": 1,
    "q": {
     "0.05": 114.45,
     "0.1": 126.8,
     "0.25": 140.0,
     "0.5": 152.5,
     "0.75": 170.75,
     "0.9": 186.0,
     "0.95": 201.1
    }
   },
   "…"
  ],
  "seasonal_naive+cqr": [
   {
    "target_date": "2026-03-28",
    "lead": 1,
    "q": {
     "0.05": 122.45,
     "0.1": 122.8,
     "0.25": 137.0,
     "0.5": 152.5,
     "0.75": 173.75,
     "0.9": 190.0,
     "0.95": 193.1
    }
   },
   "…"
  ]
 }
}
```

**Preview a decision**

```http
POST /api/v1/plans/preview

{"run_id": "f51d758b-3006-4e78-94e7-039255a4870d", "series_id": "c73ea2fb-70fa-4501-8206-888861de908d", "target_date": "2026-03-28", "model": "seasonal_naive", "shortage_cost": 600, "excess_cost": 250}
```

`200`

```json
{
 "critical_ratio": 0.7059,
 "recommended_qty": 168,
 "unconstrained_qty": 168,
 "capacity_binding": false,
 "expected_loss": 7357.84,
 "chosen_qty": 168,
 "chosen_expected_loss": 7357.84,
 "distribution": {
  "method": "piecewise-linear quantile interpolation between emitted levels, linear tail extrapolation, clipped at 0, 2000 equal-probability mid-points",
  "levels": [
   0.05,
   "…"
  ],
  "values": [
   114.45,
   "…"
  ]
 },
 "alternatives": [
  {
   "policy": "cost_aware",
   "qty": 168,
   "expected_loss": 7357.84
  },
  "…"
 ],
 "curve": [
  [
   0,
   "…"
  ],
  "…"
 ],
 "forecast_origin": "2026-03-27",
 "stale": false
}
```

**Rejected: a cost below one**

```http
POST /api/v1/plans/preview

{"run_id": "f51d758b-3006-4e78-94e7-039255a4870d", "series_id": "c73ea2fb-70fa-4501-8206-888861de908d", "target_date": "2026-03-28", "model": "seasonal_naive", "shortage_cost": 0, "excess_cost": 250}
```

`422`

```json
{
 "error": {
  "code": "validation",
  "message": "request validation failed",
  "field_errors": {
   "shortage_cost": "Input should be greater than 0"
  },
  "retryable": false,
  "trace_id": "89068f7afa9544c59c8184a8f644b91f"
 }
}
```

**Request an export**

```http
POST /api/v1/exports

{"run_id": "f51d758b-3006-4e78-94e7-039255a4870d", "kind": "forecasts"}
```

`201`

```json
{
 "id": "48cf6525-a365-495a-a386-3110262f16bb",
 "kind": "forecasts",
 "expires_at": "2026-12-26T16:05:58.752791Z",
 "download_url": "/api/v1/exports/48cf6525-a365-495a-a386-3110262f16bb/download"
}
```

**Rejected: export without the permission**

```http
POST /api/v1/exports

{"run_id": "f51d758b-3006-4e78-94e7-039255a4870d", "kind": "forecasts"}
```

`403`

```json
{
 "error": {
  "code": "forbidden",
  "message": "role 'viewer' may not export",
  "field_errors": {},
  "retryable": false,
  "trace_id": "bb2ff1296860413f97af7158445c071a"
 }
}
```

**Rejected: rate or limit out of range**

```http
PUT /api/v1/settings/limits

{"active_jobs": 9999}
```

`422`

```json
{
 "error": {
  "code": "validation",
  "message": "limits out of range",
  "field_errors": {
   "active_jobs": "must be 1 to 50"
  },
  "retryable": false,
  "trace_id": "3022d10686574cedbf050dd7e7b46aca"
 }
}
```

**Rejected: missing or wrong CSRF token**

`403`

```json
{
 "error": {
  "code": "csrf",
  "message": "missing or invalid CSRF token",
  "field_errors": {},
  "retryable": false,
  "trace_id": "5a17ba202f3e4f04be9a795a679f8c55"
 }
}
```

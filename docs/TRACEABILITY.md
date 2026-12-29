# Traceability

Requirement → source → test → status. VERIFIED means the named test or run passed; the run is in
[VERIFICATION.md](../VERIFICATION.md). Paths are under `src/chronos_x/` and `tests/` unless given in full.

## Verification matrix (§12)

| ID | Source | Test | Status |
|---|---|---|---|
| T01 | `ingestion/revisions.py`, `db/repositories.py` | `unit/test_revisions.py`, `integration/test_api.py::test_t01_*` | VERIFIED |
| T02 | `features/lags.py`, `chronos/selection/origins.py`, covariate vintages in `chronos/interfaces.py` | `unit/test_forecasting.py::test_t02_*`, `research/test_model_contracts.py::test_t02_*`, `property/test_invariants.py` | VERIFIED |
| T03 | `ingestion/replay.py`, `ingestion/kafka.py` | `integration/test_replay.py`, `streaming/test_kafka.py` | VERIFIED |
| T04 | `chronos/statistical/naive.py`, `evaluation/metrics.py` | `unit/test_forecasting.py::test_t04_*` | VERIFIED |
| T05 | baselines, minimum history per model | `test_t05_*` | VERIFIED |
| T06 | `chronos/registry.py`, `mlops/artifacts.py` | `research/test_model_contracts.py::test_t06_*` | VERIFIED |
| T07 | `tidy_quantiles`, `chronos/uncertainty/scenarios.py`, `janus/trace.py` | `test_ensemble_scenarios.py::test_t07_*`, `test_janus.py::test_unmatured_*`, `property/` | VERIFIED |
| T08 | `oracle/newsvendor.py`, `allocation.py`, `solver.py` | `unit/test_optimization.py`, `unit/test_allocation.py`, `apps/web/src/lib/decision.test.ts` | VERIFIED |
| T09 | `oracle/allocation.py::explain_infeasible` | `test_allocation.py::test_t09_*`, `test_laboratory.py::test_infeasible_*`, `property/` | VERIFIED |
| T10 | `janus/drift.py`, `janus/jobs.py::analyse`, `evaluation/regimes.py` | `unit/test_janus.py`, `integration/test_governance.py::test_monitoring_*`, drift replay | VERIFIED |
| T11 | `janus/governance.py` | `integration/test_governance.py`, `integration/test_rollback.py` | VERIFIED |
| T12 | `api/dependencies.py`, `auth/`, `db/roles.py` | `security/*`, `integration/test_api.py`, `e2e/tenant_isolation.spec.ts` | VERIFIED |
| T13 | `worker/main.py`, `api/submit.py` | `integration/test_worker.py`, `test_api.py::test_t13_*` | VERIFIED |
| T14 | UI and API | `apps/web/e2e/demo.spec.ts` (includes the export) | VERIFIED |
| T15 | `ops.py::restore_test`, feature version in manifests | `integration/test_restore.py`, `test_model_contracts.py::test_t15_*` | VERIFIED |
| T16 | `oracle/experiments.py` | `unit/test_experiments.py` | VERIFIED |

## Endpoints (§10)

All minimum routes exist; `unit/test_contracts.py::test_every_required_route_exists` lists them, and
[API.md](API.md) documents each with examples of accepted and refused calls.

| Group | Test | Status |
|---|---|---|
| sessions, me, OIDC | `security/test_sessions.py`, `test_oidc.py` | VERIFIED against a local fake provider; no real identity provider was used |
| imports, events, replays, series, snapshots | `test_api.py`, `test_ingestion_api.py`, `test_uploads.py` | VERIFIED |
| forecasts, backtests, runs, SSE | `test_worker.py`, `test_model_jobs.py`, `test_laboratory.py` | VERIFIED |
| scenarios, plans, experiments, outcomes | `test_laboratory.py`, `test_worker.py` | VERIFIED |
| training, challengers, models, approvals, rollback, drift | `test_governance.py`, `test_adaptation.py`, `test_rollback.py` | VERIFIED |
| exports, audit, members, settings | `test_admin.py` | VERIFIED |

## Screens (§11)

Login, Overview and import, Series explorer, Forecast studio, Backtests, Decision lab, Experiments, Drift, Registry,
Run history, Audit, Settings. Browser journeys, axe (WCAG A and AA, light and dark), 320 px and keyboard checks:
VERIFIED. Upload mapping preview (`/imports/preview`, `test_uploads.py`, `governance.spec.ts`): VERIFIED.

## Models (§6)

| Model | Status |
|---|---|
| Last value, seasonal naive, trailing mean, drift, Croston, ETS, ARIMA, SARIMA, SARIMAX | VERIFIED |
| Random forest, scikit-learn GBT, XGBoost, LightGBM | VERIFIED |
| LSTM, N-BEATS, TFT, PatchTST (compact, CPU) | VERIFIED as implementations. Only the LSTM is benchmarked. |
| Equal, weighted and selector ensembles; rolling CQR | VERIFIED |
| Bottom-up joint paths | VERIFIED |
| MinT | VERIFIED as a function |

## Security (§9)

Control by control in [SECURITY_CONTROLS.md](SECURITY_CONTROLS.md), threats in [THREAT_MODEL.md](THREAT_MODEL.md).

## Not done, and why

| Requirement | Status | Reason |
|---|---|---|
| Research profile: every model at 7/30/90 days, repeated seeds, ablations | UNVERIFIED | estimated at days on this CPU; the protocol was reduced before any final evaluation |
| Import wizard: choosing zone, frequency and dimensions | PARTIAL | columns are mapped and missing ones get documented defaults; uploaded series are daily and use UTC |
| GPU runs | BLOCKED | no GPU on this machine |
| M5 subset | BLOCKED | needs data the owner must download under its licence |
| Real identity provider and its MFA | BLOCKED | needs an account; tested with a local provider |
| CI on GitHub | UNVERIFIED | nothing has been pushed |
| Encryption at rest, managed keys, TLS | UNVERIFIED | deployment concerns; the setup listens on loopback only |
| `configs/{research,streaming,secure-test,costs}.yaml` | not created | streaming and security settings live in compose and the tests; costs are fixed in the profile and protocol files. An unread file would mislead. |

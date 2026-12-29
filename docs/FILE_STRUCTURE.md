# File structure

What exists today. The target map is in CHRONOS-X-MASTER.md §4; several small files named there were merged where one
module holds the whole idea.

```text
pyproject.toml, uv.lock      Python 3.12 project, exact versions
compose.yaml                 PostgreSQL; profiles: streaming (Redpanda), observability (Prometheus, Grafana, Jaeger)
alembic.ini, migrations/     schema, runtime roles and row security, stream identity, confirmation and retention
configs/                     smoke, local, benchmark-smoke profiles; protocol, promotion, drift, limits rules
contracts/                   OpenAPI and JSON schemas generated from the code
infra/                       Dockerfile, Prometheus, alerts, Grafana, scanner settings
scripts/*.sh, *.ps1          thin wrappers over the CLI
.github/workflows/           ci, security, research
src/chronos_x/
  cli.py                     every command
  ops.py                     backup, restore drill, retention, workspace erasure
  contracts.py               writes contracts/
  core/                      settings, config files and limits, clock, errors
  auth/                      sessions, permissions, OIDC
  db/                        tables, transactions with tenant context, roles, queries
  ingestion/                 validation, revisions, covariates, replay, broker consumer
  analytics/                 diagnostics (STL, ACF, unit roots), Parquet partitions read by DuckDB
  features/lags.py           origin-relative features
  chronos/                   statistical, tabular, neural models; selection; uncertainty; registry of names
  janus/                     drift detectors, scoring trace, promotion rules, governance, states, jobs
  oracle/                    newsvendor, CP-SAT allocation, policies, joint paths, A/B laboratory, simulator
  evaluation/                metrics, locked benchmark, drift replay
  mlops/                     signed bundles, MLflow mirror
  observability/             audit, signed checkpoints, metrics, tracing, resources
  worker/                    leased job loop and job handlers
  api/                       app, dependencies, job submission, routes/
  fixtures/generate.py       SYNTHETIC demand
tests/{unit,property,research,integration,security,streaming}/
apps/web/src/                api client and hooks, components, pages, lib, styles
apps/web/e2e/                browser journeys, accessibility, isolation, screenshots, recorded tour
docs/                        this folder; adr/ decisions; benchmarks/ raw results; screenshots/; demo/ recorded tour
data/ (ignored)              raw files, artifacts, partitions, keys, backups, logs, benchmark rows
```

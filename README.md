<div align="center">

# CHRONOS X

**How many should we prepare tomorrow, what could go wrong, and has the model stopped working?**

A forecasting and decision workstation that remembers what was known when, turns uncertainty into a quantity,
and notices when its own model goes stale.

![Python 3.12](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-API-009688?logo=fastapi&logoColor=white)
![PostgreSQL 17](https://img.shields.io/badge/PostgreSQL-17-4169E1?logo=postgresql&logoColor=white)
![React 19](https://img.shields.io/badge/React-19-20232A?logo=react&logoColor=61DAFB)
![TypeScript](https://img.shields.io/badge/TypeScript-strict-3178C6?logo=typescript&logoColor=white)
![Data: synthetic](https://img.shields.io/badge/data-synthetic-B45309)
[![Licence: MIT](https://img.shields.io/badge/licence-MIT-2E7D32)](LICENSE)

[Quick start](#quick-start) · [Results](#results) · [How it works](#how-it-works) · [Documentation](#documentation) · [Limits](#limits)

<a href="docs/demo/chronos-x-tour.mp4"><img src="docs/demo/chronos-x-tour.gif" width="860" alt="Short preview of the tour: the sign-in page, a forecast with its range, and the recommended quantity moving with the costs"></a>

**[Watch the full tour](docs/demo/chronos-x-tour.mp4)** · 2 min 32 s, captions on screen, no sound

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/desktop-dark-forecast.png">
  <img src="docs/screenshots/desktop-light-forecast.png" width="860" alt="Forecast studio: two models with their prediction bands, a backtest leaderboard and the error by lead day">
</picture>

</div>

## The problem

A hotel decides every evening how many breakfasts to prepare. Too few and guests go without. Too many and food is
thrown away. The most accurate forecast does not settle this, because the two mistakes cost different amounts:

> Demand is 10. A missing portion costs 10, a wasted one costs 1. Preparing 9 is off by one and costs **10**.
> Preparing 12 is off by two and costs **2**.

CHRONOS X covers the whole decision: the data as it was known, the forecast, the quantity, and what happened next.
The same approach fits any perishable or capacity-limited daily demand.

> [!NOTE]
> All data is **synthetic**. The generator is in this repository, and its hidden demand is used only to score decisions
> afterwards. No real business has used this system.

## What it does

| Part | Job | How |
|---|---|---|
| **CHRONOS** | Forecast with honest uncertainty | 17 statistical, tree and neural models, 3 ensembles, conformal calibration, tests on past evenings |
| **ORACLE** | Turn a forecast into a quantity | newsvendor quantile, exact allocation of a shared kitchen (CP-SAT), simulated A/B tests |
| **JANUS** | Notice change and adapt safely | drift detection, challenger models, approval by a second person, rollback |

- **No peeking at the future.** Every report is stored with the moment it became visible. Corrections are added, never
  written over, so any past forecast can be repeated exactly.
- **Your files fit.** Upload CSV or Parquet, match your own column names, and see every rejected row with its reason.
- **Impossible plans are explained.** The solver names the rule that cannot be met instead of returning a bad order.
- **Workspaces are separate.** PostgreSQL row-level security, six roles, signed model files and an audit trail.

<table>
  <tr>
    <td width="50%"><img src="docs/screenshots/desktop-light-decision.png" alt="Decision lab: recommended quantity and expected loss by quantity"><br><b>Decision lab.</b> Change the costs and watch the quantity move.</td>
    <td width="50%"><img src="docs/screenshots/desktop-light-drift.png" alt="Drift screen: monitoring state and signals"><br><b>Drift.</b> Has the model stopped working?</td>
  </tr>
  <tr>
    <td><img src="docs/screenshots/desktop-light-series.png" alt="Series explorer: history as it was known at a chosen time"><br><b>Series explorer.</b> See the data as it was known earlier.</td>
    <td><img src="docs/screenshots/desktop-light-registry.png" alt="Model registry: evidence for a model version and its approval"><br><b>Model registry.</b> Evidence first, then a second person approves.</td>
  </tr>
</table>

## Results

Measured on 24 synthetic hotels over a final period of 180 days. The rules were
[fixed beforehand](configs/protocol.yaml), and every look at that period is [logged](docs/benchmarks/holdout_log.jsonl).

| Question | Answer |
|---|---|
| Does the chosen ensemble beat "same as last week"? | **Yes**, its error score is 24% lower (95% interval 20% to 28%) |
| Was it the best model? | **No.** ETS, a classical method, was 28% lower and beat the machine learning models |
| Do the 80% intervals hold 80% of days? | **No**, 74%. They are too narrow, mostly after demand jumped |
| Do cost-aware plans lose less than a fixed rule? | **6% less** where demand was stable (3% to 9%), no gain where it changed |
| How fast is a demand jump noticed? | After **5 days**, with no false alarm in 123 days in either workspace |

Why ETS won, and what else did not work, is explained in the [evaluation](docs/EVALUATION.md).

## Quick start

You need **Python 3.12**, **Node.js 22 or newer** and **Docker**. It runs on a laptop CPU, without a GPU or a cloud
account.

```powershell
git clone https://github.com/DivyangUGitHub/CHRONOS-X.git
cd CHRONOS-X
Set-ExecutionPolicy -Scope Process Bypass   # allows the scripts in this window only

.\scripts\doctor.ps1    # read-only check of your machine
.\scripts\setup.ps1     # creates .env with new passwords, installs locked versions, starts PostgreSQL
.\scripts\seed.ps1      # synthetic demo workspaces
.\scripts\start.ps1     # http://127.0.0.1:8000
```

Every script has a Bash twin, for example `bash scripts/setup.sh`. So far everything was run on Windows 11 only.

Sign in as `analyst@northwind.demo`. The password was generated on your machine and is in
`data/demo_credentials.json`. Then: import the sample, run a forecast, open the decision lab, commit a plan and advance
the simulated day. The [demo script](docs/DEMO.md) walks through it in 90 seconds or five minutes.

<details>
<summary><b>More commands</b></summary>

| Command | Does |
|---|---|
| `scripts/demo` | the same workflow without a browser |
| `scripts/test` | lint, types, backend and frontend tests, production build |
| `scripts/e2e.sh` | browser tests against a disposable database |
| `scripts/security` | secret, dependency, image and licence checks |
| `scripts/train`, `scripts/evaluate` | train a candidate or run a backtest through the running API |
| `scripts/benchmark -Profile smoke` | the locked benchmark on a small data set, about 5 minutes |
| `scripts/backup`, `scripts/restore_test` | back up, then prove that the backup can be restored |
| `scripts/stop` | stop only what this project started |
| `docker compose --profile observability up -d` | Prometheus, Grafana and Jaeger |

</details>

## How it works

```mermaid
flowchart LR
  I[Files, API events<br/>or a Kafka stream] --> L[(Append-only<br/>revision ledger)]
  L --> S[Snapshot of what<br/>was visible then]
  S --> F[Models, backtests<br/>and calibration]
  F --> D[Costs and capacity<br/>become a quantity]
  D --> O[Actual demand]
  O --> M[Drift monitor]
  M -->|challenger, then approval| F
```

A React client talks to a FastAPI service on the same origin. Long work runs in a separate worker that leases jobs from
PostgreSQL, so a crash or a page refresh loses nothing. Details are in the [architecture](docs/ARCHITECTURE.md) and its
[decision records](docs/adr).

| Layer | Built with |
|---|---|
| Models | statsmodels, scikit-learn, LightGBM, XGBoost, PyTorch |
| Optimisation | OR-Tools CP-SAT |
| Backend | FastAPI, SQLAlchemy 2, Alembic, PostgreSQL 17 |
| Data | Polars, DuckDB, PyArrow, optional Redpanda |
| Frontend | React 19, TypeScript, Vite, ECharts, three.js, TanStack Query, Inter Tight, Pinyon Script and Julius Sans One (SIL OFL) |
| Quality | pytest, Hypothesis, mypy, Ruff, Vitest, Playwright, axe |
| Operations | Docker Compose, Prometheus, Grafana, Jaeger, MLflow |

<details>
<summary><b>Repository layout</b></summary>

```text
src/chronos_x/
  ingestion/      validation, revisions, replay, stream consumer
  chronos/        models, ensembles, calibration
  oracle/         costs, allocation, experiments, simulator
  janus/          drift, challengers, approval, rollback
  evaluation/     metrics, locked benchmark, drift replay
  api/  worker/   HTTP routes and background jobs
  auth/  db/  mlops/  observability/
apps/web/         React client and browser tests
migrations/       database schema and row-level security
configs/          profiles and the evaluation protocol
tests/            unit, property, integration, security, streaming
docs/             guides, decision records, raw benchmark results
```

</details>

## Quality checks

There are 286 backend tests and 22 browser checks. They cover data leakage, tenant isolation, solver results against
brute force, crash recovery, a restore drill and WCAG A and AA rules in both themes. What was run, and what was not, is
recorded in [VERIFICATION.md](VERIFICATION.md).

## Documentation

| You want to | Read |
|---|---|
| judge the science | [Evaluation](docs/EVALUATION.md) · [Experiments](docs/EXPERIMENTS.md) · [Model cards](docs/MODELS.md) |
| understand the design | [Architecture](docs/ARCHITECTURE.md) · [Decision records](docs/adr) · [File structure](docs/FILE_STRUCTURE.md) |
| call the API | [API guide](docs/API.md) · [OpenAPI contract](contracts/openapi.json) · [Data dictionary](docs/DATA_DICTIONARY.md) |
| run and maintain it | [Runbook](docs/RUNBOOK.md) |
| review its security | [Threat model](docs/THREAT_MODEL.md) · [Controls](docs/SECURITY_CONTROLS.md) |
| see what is unfinished | [Status](STATUS.md) · [Final audit](FINAL_AUDIT.md) · [Traceability](docs/TRACEABILITY.md) |

## Limits

- It has never seen real demand, so it proves no real savings.
- It is built for one machine and listens on the local address only. A deployment still needs TLS, managed keys and an
  identity provider with a second factor.
- The neural networks are small versions of the published designs. Only the LSTM was benchmarked, on 4 hotels.
- Interval coverage is measured, not guaranteed.

## Licence

[MIT](LICENSE). The libraries it uses keep their own licences.

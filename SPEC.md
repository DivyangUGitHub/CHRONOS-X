# SPEC

The authoritative product specification is [CHRONOS-X-MASTER.md](CHRONOS-X-MASTER.md) (unchanged).
This file records implementation decisions that refine it. Engineering standards: [CLAUDE.md](CLAUDE.md).

## Time semantics

- `period` is the local business date of a series; all instants are stored in UTC.
- `visible_at = max(available_at, received_at)`. In `retrospective` imports, `received_at` is set to
  `available_at` (simulated receipt) and the import is labelled `retrospective`.
- A snapshot at cutoff C contains, per (series, period), the highest revision with `visible_at <= C`
  (inclusive); ties break on later `visible_at`, then id. A NULL value is a tombstone. Snapshot membership
  is materialised, so later imports cannot change an existing snapshot.
- Workspace clock: each simulation tenant has `sim_date`; its visible cutoff is `sim_date 20:00 UTC`.
  Plans are made that evening for `sim_date + 1`. APIs refuse cutoffs after the clock.

## Synthetic smoke data (all SYNTHETIC)

Seed 42, 420 days from 2025-03-03, clock starts at day 389. Per series three RNG streams (latent demand,
reporting, historical preparation policy) via `SeedSequence.spawn`. Demand: negative binomial (dispersion 30)
around base × weekday profile × annual sine × holidays × planned two-day events × slumps × one hidden regime
shift (Northwind ×1.22 from day 330, Harbor ×0.82 from day 345). Observed sales = min(demand, prepared);
censored flag kept. ~1.5% missing days, ~2% late first reports, ~6% under-reported then corrected 1–3 days
later at 12:00 UTC. Five invalid rows are appended to each sample file to exercise quarantine.

## Forecasting contract

`fit(history, max_lead)` then `predict(targets, quantiles) -> (n_targets, n_quantiles)`, monotone and
non-negative. Quantile levels emitted: 0.05, 0.10, 0.25, 0.50, 0.75, 0.90, 0.95. Censored days are masked
as labels. Backtest origins are weekly, expanding window, ending `horizon + 2` days before the cutoff so
every target has matured.

## Decision rule

Expected loss is minimised exactly over integers 0..ceil(max scenario) against 2,000 equal-probability
scenarios from the piecewise-linear quantile function (linear tails, clipped at 0). Capacity restricts the
feasible prefix. Smallest quantity wins ties. Costs are integers in minor currency units.

## Local benchmark data (SYNTHETIC)

`fixtures/generate.py::local_tenants`: two workspaces of 12 hotels, 1,460 days, seed 42. Meridian changes level inside
the final evaluation period; Lakeside changed long before it and is the stable control. The protocol in
`configs/protocol.yaml` was reduced for CPU time **before** the first look at the local holdout. Each look is logged in
`docs/benchmarks/holdout_log.jsonl`.

## Requests

Request bodies refuse unknown fields. A misspelt `as_of` would otherwise silently freeze a different instant.

## Adaptation

States and permitted actors are listed in `janus/states.py`. The system may propose nothing by itself: a challenger
needs shadow evidence that meets `configs/promotion.yaml`, a proposal, and approval by a different person. Approval is
bound to the digests of artifact, evidence and rules, and expires after 24 hours.

## Sensitive actions

Exports, approvals, rollback and membership changes need an identity confirmation from the last 15 minutes.

## Roles

Viewer, analyst, ML engineer, reviewer, tenant administrator, auditor. The matrix is in `auth/permissions.py`; an
administrator can revoke single rights from a member.

# Final audit

2026-12-26. Windows 11, 12 logical CPUs, 16 GB memory, no GPU.
At the time of the audit nothing was committed, pushed or deployed. The audit was done by the same assistant that wrote the code, so it is a
second reading against the specification and not an independent review.

## Verdict

The product runs from a clean copy and covers every section of the specification at laptop scale. **It is a
demonstrator on synthetic data, not a production release.** The research profile, public data and a real deployment are
missing; each is listed below.

## Evidence

Commands and outputs are in [VERIFICATION.md](VERIFICATION.md). Requirement by requirement:
[TRACEABILITY.md](docs/TRACEABILITY.md).

| Area | Evidence | Status |
|---|---|---|
| Point-in-time data (§5) | T01 to T03, replay, stream equals batch, Parquet manifests, column mapping | VERIFIED |
| Forecasting (§6) | T02, T04 to T07; 17 models with fit, predict, save and reload tests | VERIFIED |
| Drift and learning (§7) | T10, T11; replay on a known change | VERIFIED |
| Decisions and experiments (§8) | T08, T09, T16; exact solver against brute force | VERIFIED |
| Security (§9) | T12, scans, threat model, 13 mapped ASVS chapters | VERIFIED on loopback; TLS and a real identity provider are not |
| API and jobs (§10) | T13, generated contract, examples from a real run | VERIFIED |
| Interface (§11) | T14, 17 browser tests, axe, 320 px, keyboard | VERIFIED |
| Backup and restore (§13) | T15, restore drill on the demo database: 588 forecast values identical | VERIFIED |
| Clean installation (§13) | source archive in an empty directory: setup, seed, start, demo, reset, all tests | VERIFIED |
| Benchmark (§6, §13) | local profile, protocol locked before the first look | PARTIAL, see below |

URLs observed while running: application `http://127.0.0.1:8000`, API docs `/api/docs`, Prometheus `:9090`, Grafana
`:3001`, Jaeger `:16686`.

## Model coverage

| Families | Implemented and tested | In the benchmark |
|---|---|---|
| Baselines and statistical | 9 | seasonal naive, ETS |
| Trees | 4 | LightGBM, random forest |
| Neural | 4 | LSTM, on 4 of 24 hotels |
| Ensembles | 3 | weighted |

## Answers to the four research questions

1. The ensemble beat the weekly baseline (24%) and the best single model chosen on validation. ETS still beat it.
2. Calibration did **not** repair the coverage of the chosen model (73.5% to 73.0%, target 80%).
3. The cost-aware policy lost 6% less where demand was stable. Where demand changed it showed no gain.
4. Refitting on an alarm was as good as a monthly refit, not better, with four refits instead of six.

## Assumptions

- The synthetic generator resembles hotel breakfasts. This has not been checked against real data.
- Shortage and waste costs are illustrative.
- Uploaded files without an availability time are assumed visible at 06:00 UTC the next day.
- The host computer and whoever owns the database are trusted.

## Release blockers for real use

| Blocker | What is needed |
|---|---|
| No real data | a pilot data set and a repeat of the locked evaluation |
| Intervals too narrow after a change | a wider or adaptive calibration, tested on a fresh final period |
| No TLS, managed keys or encrypted storage | a hosting decision |
| Privileged accounts without a second factor | a real identity provider with MFA |
| CVE-2026-92786 in LightGBM, no fixed version | review by 2027-01-31; only signed bundles are loaded meanwhile |
| CI never ran | push to a repository and read the first run |

## Residual risks

- One seed and one synthetic world. The ranking of models may differ elsewhere.
- The final period has now been seen. Any model changed because of it needs a new final period.
- The benchmark code was edited while the long run was in progress. Forecasting and scoring did not change; the
  allocation solver's stopping rule did. Rerunning takes about an hour and a half.
- Rate limits live in one process. Several API processes would each count separately.
- An early development log contained the local database owner password. It opens nothing beyond this computer; rotate it
  as described in the [runbook](docs/RUNBOOK.md).

## Next concrete action

Commit the tree, push it to a private repository and read the first CI run.

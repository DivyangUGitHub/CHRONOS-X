# STATUS

Last updated: 2026-12-27. Statuses: VERIFIED · PARTIAL · FAILED · BLOCKED · UNVERIFIED.
Commands and outputs: [VERIFICATION.md](VERIFICATION.md). Requirement map: [docs/TRACEABILITY.md](docs/TRACEABILITY.md).

| Milestone | Status | What is there |
|---|---|---|
| M0 environment, ledger test | VERIFIED | |
| M1 smoke workflow | VERIFIED | browser and CLI |
| M2 data contracts, replay, EDA | VERIFIED | CSV, Parquet, events, tombstones, covariate vintages, replay, STL/ACF/unit roots, Parquet partitions |
| M3 forecasting | VERIFIED | 9 statistical, 4 tree and 4 compact neural models, ensembles, CQR, hierarchy, signed registry |
| M4 ORACLE | VERIFIED | newsvendor, CP-SAT with CVaR, policy comparison, A/B laboratory |
| M5 JANUS | VERIFIED | monitoring, challenger, approval, rollback, drift replay on 24 hotels |
| M6 screens, streaming, security, telemetry | VERIFIED | on loopback; no TLS, no real identity provider |
| M7 benchmark, clean install, audit | PARTIAL | local profile done, clean install and audit done; the research profile was not run |

## Known limits

- All data is SYNTHETIC. Nothing is shown about real demand or real savings.
- Sold-out days are masked, so demand above the usual preparation level is under-represented.
- Coverage under drift is observed, never guaranteed.
- The neural networks are small versions; their results say nothing about the published models.
- One machine, loopback only. Rate limits live in one API process. No deployment.
- CI workflows have never run on GitHub.
- Uploaded series are daily and use UTC; the import form cannot choose zone, frequency or dimensions.
- Release blockers and residual risks: [FINAL_AUDIT.md](FINAL_AUDIT.md).

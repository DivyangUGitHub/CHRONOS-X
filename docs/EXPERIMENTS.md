# Experiments

A log of the studies that were run, in order. Every look at the final period is recorded by the program itself in
[holdout_log.jsonl](benchmarks/holdout_log.jsonl). All data is synthetic, seed 42; the smoke files use seed 7.

| Study | Command | Question | Outcome | Raw numbers |
|---|---|---|---|---|
| Benchmark | `chronos benchmark --profile local` | Which model, at which horizon? | Validation chose the weighted ensemble; it beat the baseline by 24%; ETS beat it | [json](benchmarks/local-benchmark.json) |
| Calibration | same run | Does CQR repair coverage? | No for the ensemble (73.5% to 73.0%), partly for LightGBM (62% to 68%) | same file |
| Decisions | same run | Do cost-aware plans lose less than a fixed rule? | 6% less on stable demand, no detectable gain after a jump | same file |
| Error analysis | `python scripts/error_analysis.py` | Why did ETS win? | Trees cannot follow a level they never saw. Done after the fact. | [json](benchmarks/local-error-analysis.json) |
| Drift replay | `chronos drift-replay --profile local` | How fast is a change noticed, and which refit helps? | 5 days; any refit on full history beat a frozen model; a short window forgets | [json](benchmarks/local-drift.json) |
| Hierarchy | `chronos hierarchy --profile local` | Add up hotels, or reconcile with MinT? | MinT better after the jump, no useful difference otherwise | [json](benchmarks/local-hierarchy.json) |

The `benchmark-smoke` files hold the same studies on 6 hotels. They check that the programs work and are not results.

## Decisions made before looking

- The final period is the last 180 days and is not used for choosing anything.
- The primary score, the selection rule, the bootstrap and the minimum of five independent blocks are in
  [protocol.yaml](../configs/protocol.yaml).
- Model settings are the defaults in the code. No tuning trials were run.

## Not run

- Repeated seeds, ablations and a tuning study. One seed cannot separate luck from skill in the synthetic world.
- N-BEATS, TFT and PatchTST in the benchmark. They are tested as implementations only.
- Public data such as M5, which needs its owner's licence to be accepted by you.

## A/B tests inside the application

The experiment screen analyses simulated rollouts, not customers. It refuses a verdict when the split between groups is
wrong, refuses repeated looks at a test planned for one, and reports the interval. `tests/unit/test_experiments.py` checks its false alarm rate.

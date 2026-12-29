# ADR 2: observations are an append-only revision ledger

**Status:** accepted, 2026-12-25

**Context.** Hotels correct reports days later. A backtest that uses the corrected value flatters every model.

**Decision.** Store each report as a revision with the time it became visible. Snapshots pick the highest
visible revision per day and materialise the row references with a digest. A deletion is a revision without a
value.

**Consequences.** Any past forecast can be reproduced and leakage can be tested. Reads need an as-of step, and
storage grows with corrections (about 6% here). Erasing a workspace is an explicit owner command.

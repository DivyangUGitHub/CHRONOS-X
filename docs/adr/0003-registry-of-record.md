# ADR 3: PostgreSQL decides, MLflow mirrors

**Status:** accepted, 2026-12-26

**Context.** The specification asks for MLflow tracking and registry. It also asks for approvals bound to exact
digests, atomic alias changes and tenant policies, which MLflow's local store does not enforce.

**Decision.** Versions, approvals and the champion alias live in PostgreSQL under row-level security. Training
runs, metrics and aliases are mirrored to a private local MLflow store for browsing.

**Consequences.** An MLflow failure is logged and never blocks or decides a promotion. The two can differ after
such a failure; PostgreSQL is right.

# ADR 1: durable jobs live in PostgreSQL

**Status:** accepted, 2026-12-25

**Context.** Forecast runs take seconds to minutes and must survive crashes. The first run should not need a
message broker.

**Decision.** `runs` is the queue. Workers claim rows with `FOR UPDATE SKIP LOCKED`, hold a renewable lease and
carry a fencing token. Results, registry changes and the final state commit in one transaction that checks the
token.

**Consequences.** A job and its results can never disagree, and there is no second system to back up. Polling
adds up to a second of delay. Throughput is bounded by PostgreSQL, far above what this product needs.

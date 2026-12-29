# ADR 5: row-level security with two runtime roles

**Status:** accepted, 2026-12-26

**Context.** One forgotten `WHERE tenant_id` would expose another workspace.

**Decision.** The API and the worker connect as roles that own nothing and cannot bypass policies. The tenant is
set per transaction with `set_config(..., is_local => true)`; without it, policies return no rows. Sign-in uses
narrow `SECURITY DEFINER` lookups. The worker sees the queue only while no tenant is set.

**Consequences.** Tests found and closed two over-broad grants. Every new table needs a policy, and pooled
connections cannot leak context. Migrations and backups run as the owner.

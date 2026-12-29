# Threat model

Scope: this repository running on one machine, plus the settings a connected deployment would change. Only the
owned application was tested, with controlled fixtures. This is not a certification.

## Assets

Demand history and forecasts per workspace; preparation plans and costs; sessions and passwords; the model
release key; the audit trail; database backups.

## Trust boundaries and abuse cases

| Boundary | Abuse case | Mitigation | Evidence | Residual risk |
|---|---|---|---|---|
| Browser → API | Forged state change from another site | SameSite=Strict cookie, CSRF header, same origin only | `test_csrf_and_authentication_required` | A script on the same origin; CSP limits this |
| Browser → API | Stolen or unattended session | Hashed tokens, idle and absolute expiry, revocation, password again for exports, approvals and access changes | `test_sessions.py` | Up to 15 minutes after a sign-in |
| API → rows | Reading another workspace by id, count, stream or export | Scoped queries, forced row security, one 404 for foreign and unknown | `test_tenant_isolation`, `test_row_security.py`, `tenant_isolation.spec.ts` | A database owner sees everything |
| File parser | Archive, executable, malformed or very large file | Type allowlist, bounded read, row and expansion limits, no execution, random names | `test_uploads.py` | Native Parquet code runs in the API process, without its own sandbox |
| Spreadsheet export | Cell that runs as a formula | Leading apostrophe on text that starts a formula | `test_export_cells_cannot_become_formulas` | A user can remove it |
| Broker | Events for another workspace, duplicates, poison messages | One topic per workspace, offset stored with the events, dead letters | `tests/streaming/test_kafka.py` | Broker ACLs and TLS must be configured by the deployer |
| Worker | Crashed or stale worker writes late results | Leases, fencing token, atomic finalise | `test_stale_worker_*`, `test_crashed_worker_*` | None known |
| Artifacts | Swapped or corrupted model | Signature, digests, feature version, class allowlist before parsing | `test_governance.py`, `test_model_contracts.py` | Whoever holds the release key |
| Registry | One person trains and approves | Requester cannot decide; approval binds artifact and evidence digests and expires | `test_governance.py` | Two colluding people |
| Audit trail | Editing history | No UPDATE or DELETE grant; signed checkpoints outside the database | `test_admin.py`, `test_restore.py` | Someone with both the database and the key |
| Identity provider | Forged or replayed sign-in | PKCE, state, nonce, pinned algorithms, issuer, audience and expiry checks, second factor for privileged roles | `test_oidc.py` (local test provider) | Not tried against a commercial provider |
| CI and supply chain | Changed action or vulnerable package | Locked dependencies, actions pinned to commits, read-only token, no secrets | `scripts/security.sh` | Workflows have not run on GitHub |
| Backups | Restore loses policies or revocations | The drill compares policies, grants, memberships and revocations | `test_restore.py` | Backups are not encrypted by the tool; use an encrypted disk |

## Assumptions

- The demo listens on loopback, over HTTP. Any other address needs TLS in front, `CHRONOS_ENV` other than `local`
  (which turns on Secure cookies), demo sign-in off and OIDC configured. The API refuses to listen elsewhere
  while demo sign-in is on.
- The operating system account that runs the services is trusted: it can read `.env`, the release key and files.
- Synthetic data only. Real guest data would need a privacy review first.

Owner of every open item: project maintainer.

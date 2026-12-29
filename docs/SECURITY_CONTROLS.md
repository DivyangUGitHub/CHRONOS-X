# Security controls

Mapped to OWASP ASVS 4.0.3, level 2 chapters, as a verification target. No compliance or certification is
claimed. "Test" names the automated check that fails when the control is removed or broken.

| ASVS chapter | Control here | Test |
|---|---|---|
| V2 Authentication | Argon2id for local accounts, equal work for unknown addresses, sign-in rate limit; OIDC code flow with PKCE for deployments; startup fails if demo sign-in is on in production | `test_oidc.py`, `test_sessions.py`, `test_rate_limiter_*` |
| V3 Session management | Random token stored as a hash, new token per sign-in, HttpOnly and SameSite=Strict, 30 min idle, 12 h absolute, logout, revocation on role change, recent proof for sensitive actions | `test_sessions.py`, `test_role_change_ends_sessions_*` |
| V4 Access control | Permission per operation, deny by default, forced row security, no self-approval, no self-promotion | `test_row_security.py`, `test_tenant_isolation`, `test_governance.py` |
| V5 Validation and encoding | Typed bodies, bound parameters, column allowlist, formula-safe CSV, React escaping, CSP without inline script | `test_uploads.py`, `test_admin.py` |
| V6 Stored cryptography | Ed25519 signatures and SHA-256 digests from `cryptography`; secrets generated with `secrets` | `test_model_contracts.py` |
| V7 Errors and logging | One error envelope with a trace id, route templates instead of URLs, denials audited, no row values or credentials | `test_logs_hold_no_credentials_or_rows` |
| V8 Data protection | `no-store` on API answers, no tokens in browser storage, retention and workspace deletion commands | `test_failures.py` |
| V9 Communication | Loopback only in the demo; TLS is the deployer's job | not tested |
| V10 Malicious code | No eval, pickle, joblib or uploaded code; model classes come from an allowlist | ruff `S` rules, `test_model_contracts.py` |
| V11 Business logic | Idempotency keys, queue limit, evidence rules, expiring approvals | `test_t13_*`, `test_queue_limit_*` |
| V12 Files | Bounded reads, names chosen by the server, stored outside the web root | `test_uploads.py` |
| V13 API | JSON only, CSRF header, 429 with a wait time | `test_api.py`, `test_admin.py` |
| V14 Configuration | Locked versions, SBOM, vulnerability, secret and licence scans, non-root image, security headers | `scripts/security.sh` |

Excluded: V1 (documentation chapter, covered by [THREAT_MODEL.md](THREAT_MODEL.md)); mobile, SOAP and GraphQL
requirements, which have no counterpart here.

## Findings accepted for now

| Finding | Why it is accepted | Owner | Review |
|---|---|---|---|
| CVE-2026-92786, LightGBM 4.7.0, HIGH: memory corruption from a crafted model file, no fixed release | Only model text from a bundle with a valid signature reaches the parser, and nobody can upload a model | maintainer | 2027-01-31 |

## Scans

`scripts/security.sh` runs gitleaks, ruff's security rules, Trivy (packages, Dockerfile, CycloneDX SBOM), npm
audit, actionlint and a licence review, and writes reports to `data/security/`. Results of the last run are in
[VERIFICATION.md](../VERIFICATION.md).

## Keys and rotation

| Secret | Where | Rotation |
|---|---|---|
| Database passwords | `.env` | change `.env`, then `chronos db-roles` for the two runtime roles; `ALTER ROLE` for the owner |
| Metrics token | `.env`, `data/metrics_token` | delete the line from `.env`, run `chronos init-env`, restart |
| Release key | `data/keys/` | a new key invalidates existing bundles: retrain and approve again |
| Demo passwords | `data/demo_credentials.json` | `scripts/seed --reset` on a disposable demo |

## Retention

`chronos retention` deletes raw files, ended sessions and used exports older than the workspace's
`retention_days`. Observations, forecasts and the audit trail stay so results remain reproducible.
`chronos delete-workspace` erases one workspace. Copies in older backups go away when those backups are pruned
(`chronos backup --keep N`), and the MLflow mirror under `data/mlflow` must be deleted separately.

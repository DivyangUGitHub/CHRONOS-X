# Runbook

For whoever operates one CHRONOS X installation. Commands are shown for Bash; each `scripts/*.sh` has a
`scripts/*.ps1` twin. `chronos` means `.venv/Scripts/chronos` on Windows and `.venv/bin/chronos` elsewhere.

## Start, check, stop

```bash
scripts/doctor.sh          # read-only check of tools, ports and memory
scripts/setup.sh           # .env, locked dependencies, PostgreSQL, migrations, roles, npm ci
scripts/seed.sh            # SYNTHETIC demo workspaces
scripts/start.sh           # API on http://127.0.0.1:8000 and one worker
curl http://127.0.0.1:8000/ready
scripts/stop.sh            # only processes and containers of this project
```

Logs are `data/api.log` and `data/worker.log`; on Windows they are `data/api.err.log` and `data/worker.err.log`. Every API error carries a `trace_id`; search the log for it.

## Something is wrong

| Symptom | Likely cause | Action |
|---|---|---|
| `/ready` fails, `/health` works | PostgreSQL unreachable | `docker compose up -d --wait postgres`. The API and worker reconnect by themselves. |
| Runs stay `QUEUED` | no worker | See `data/worker.log`, then `scripts/start.sh`. Starting twice is safe. |
| A run is `INTERRUPTED` | its worker died | Nothing. Another worker takes it after the lease expires; the dead one can no longer write. |
| `429 queue_full` | too many active jobs | Wait or cancel runs. An administrator can raise the limit in Settings, up to the ceiling. |
| `503 storage_unavailable` on upload | disk full | Free space and upload again. The failed upload left no record behind. |
| `403 step_up_required` | sensitive action, old sign-in | Confirm the password. This is intended. |
| Forecast run `FAILED` for one model | too little history, or no convergence | Read the run's failure list. The other models are still valid. |
| Drift page says `PAUSED` | quality gate or a person | Fix the data, then have a person resume. It never resumes on its own. |
| Audit integrity mismatch | rows changed outside the application | Treat as an incident: stop writes, keep the database, compare with a backup. |

## Backup and restore drill

```bash
scripts/backup.sh --keep 7     # database, model bundles, audit checkpoints, with digests
scripts/restore_test.sh        # restores the newest backup into a disposable database
```

The drill compares row counts, roles, grants, row-security policies and revoked sessions, then repeats one stored
forecast from its frozen snapshot. It reports `FAILED` if the feature version changed, even when the numbers match.
It never touches the live database. Signing keys are deliberately not in the backup; keep them separately, or old
model bundles cannot be verified.

To recover for real: stop the API and worker, restore the dump into an empty database as the owner, run
`alembic upgrade head` and `chronos db-roles`, copy the bundles back, and start. **This last procedure has been
tested only in the form of the drill.**

## Model goes bad

1. Drift page: is it a data-quality alarm or a loss alarm? Quality problems pause adaptation; fix the data first.
2. An engineer trains a challenger. It shadows the champion over 28 matured days.
3. A different person approves or rejects. Approval is refused if the artifact, the rules or the evidence changed
   since the proposal, or after 24 hours.
4. After the switch a smoke check runs. If it fails, the old bundle returns automatically.
5. To undo later: Registry → Roll back. The previous model, features and calibration return together.

## Retention and erasure

```bash
chronos retention                                        # raw files, ended sessions, used exports
chronos delete-workspace --tenant NAME --confirm NAME    # permanent
```

Erased data remains in old backups until they are pruned with `--keep`.

## Keys and passwords

| Secret | Where | Rotate by |
|---|---|---|
| Database passwords | `.env` | change it in `.env`; run `ALTER ROLE` as the owner, or `chronos db-roles` for the two runtime roles; restart |
| Signing key for bundles and audit checkpoints | `data/keys/release_ed25519.pem` | keep the old key: bundles it signed cannot be verified without it. Retrain the champion after a change. |
| Metrics token | `.env` and `data/metrics_token` | remove it from `.env`, run `chronos init-env`, restart |

A leaked session: remove the member's rights in Settings. Permission is checked on every request, so the next one
is denied.

## Optional services

```bash
docker compose --profile streaming up -d redpanda        # broker on 127.0.0.1:19092
chronos stream-enable --tenant northwind
chronos stream-produce --tenant northwind                # SYNTHETIC events, shuffled, with duplicates
chronos stream-consume --tenant northwind --until-idle 10

docker compose --profile observability up -d             # Prometheus 9090, Grafana 3001, Jaeger 16686
```

The consumer commits an offset only after the database transaction. Replaying the topic is safe.

Alerts are in [infra/alerts.yml](../infra/alerts.yml). `JobsWaiting` and `JobsFailing` need a person first; `ApiSlow`
and `ManyRefusals` usually explain themselves in the logs.

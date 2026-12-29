# VERIFICATION

Actual commands run on Windows 11, Git Bash + PowerShell, 2026-12-25. Exit codes and outputs are as
observed. Nothing here was run in CI.

## Environment (M0)

| Check | Result |
|---|---|
| Python | 3.12.7 |
| uv | 0.14.0, installed project-locally in `.tools/` (not global) |
| Node / npm | 26.13.1 / 10.8.2 |
| Git | 2.54.0 (branch `master`, no commits) |
| Docker / Compose | 29.8.2 / 5.6.0; daemon was stopped, started Docker Desktop; VM 12 CPU, 7.6 GiB |
| Host | 12 logical CPUs, 15.7 GiB RAM (≈2.1 GiB free at audit), 112 GB free disk |
| GPU | none (no `nvidia-smi`): CPU profiles only |
| Ports | 5432, 8000, 5173 free at audit |
| Note | `ARCHITECTURE.webp` is absent; `mermaid-diagram.png` used as the conceptual architecture image |

## Test runs

| ID | Command | Exit | Observed |
|---|---|---|---|
| T01 unit | `.venv/Scripts/python -m pytest tests/unit/test_revisions.py` | 0 | 7 passed |
| T01 mutant | visibility filter replaced with `if False:` then same command | 1 | 4 failed, 3 passed (mutant killed); restored → 7 passed |
| Unit all | `pytest tests/unit` | 0 | 48 passed |
| Integration | `pytest tests/integration` (PostgreSQL `chronos_test`) | 0 | 15 passed |
| Backend gate | `bash scripts/test.sh` (ruff check, ruff format --check, mypy, pytest) | 0 | ruff clean; mypy "no issues found in 48 source files"; 63 passed |
| Frontend gate | same script: eslint, tsc, prettier --check, vitest, vite build | 0 | 2 vitest passed; build 816 kB JS |
| Knip | `npx knip` | 0 | no findings after removing 4 needless exports |
| Browser | `npx playwright test` (desktop Chrome + Pixel 7) | 0 | 12 passed, 2 skipped (desktop-only journeys) |
| CLI demo | `chronos demo` against live API + worker | 0 | full workflow, ~53 s |
| Restart | `docker compose restart postgres`, compare counts | — | `5|3|2026-03-30|1315` before and after |

## Evidence details

**T01 (DB level)** `tests/integration/test_api.py::test_t01_snapshots_through_database`: history at 10:00 →
`[100]`; at 13:00 → `[(130, first 100)]`; 10:00 snapshot digest re-read unchanged; digests differ.

**T13** two concurrent submits with one key → statuses `[200, 202]`, one run id; changed body → 409.
Stale worker: token N finalize → False after recovery; token N+1 → True; zero forecasts from token N.
Crash: worker subprocess exits 17 mid-run; after 3 s lease expiry a new worker finishes it; attempts = 2,
events include `interrupted`, exactly 2×3×7 = 42 forecast rows.

**T08** demand 10 / cu 10 / co 1 → losses 10 and 2; {8,10,14} with cu 4 co 1 → α 0.8, q 14, capacity 11 → 11;
two sites (6,5), capacity 8, cu (4,1) → (6,2) loss 3 by brute force; 25 random instances match exhaustive search.

**T04** repeating weekly sequence → zero absolute error and zero-width interval; all-identical weeks → MASE `None`.

**T02** rewriting all values after the anchor leaves feature rows identical; backtest forecasts identical when
data after the horizon changes; vectorised training matrix equals prefix-only rows.

**Smoke backtest (real run, seed 42, 6 origins, 3 northwind series, horizon 7, n = 107 matured uncensored)**

| Model | MAE | WIS | 80% coverage |
|---|---|---|---|
| gbt_quantile | 37.1 | 23.2 | 0.55 |
| seasonal_naive | 44.3 | 26.0 | 0.56 |

This is one small synthetic run, not a benchmark. Both models under-cover badly.

**First simulated decision** hotel-01 2026-03-28, GBT, cu 600 / co 250 (minor units), α 0.706: prepare 116;
hidden demand 244 (a hidden two-day event uplift) → shortage 128, loss 76,800. Recorded as observed.

**Rolling CQR (M3), real run: northwind, 3 series, horizon 7, 8 weekly origins, n = 143, 61 s, 12 fallback folds**

| Model | MAE | WIS | Cover 80 | Width 80 | Cover 90 | Width 90 |
|---|---|---|---|---|---|---|
| gbt_quantile | 32.6 | 20.7 | 0.55 | 62.9 | 0.70 | 90.0 |
| gbt_quantile+cqr | 32.6 | 19.7 | 0.73 | 101.5 | 0.86 | 152.1 |
| seasonal_naive | 43.8 | 25.8 | 0.55 | 99.0 | 0.78 | 132.4 |
| seasonal_naive+cqr | 43.8 | 25.1 | 0.77 | 144.2 | 0.87 | 177.1 |

Calibration leakage test: a correction published after the last origin leaves every calibrated fold
identical (`test_rolling_cqr_ignores_labels_not_visible_at_the_origin`). Gate after M3 additions:
`bash scripts/test.sh` exit 0, 88 passed; Playwright 12 passed.

**T03** `tests/integration/test_replay.py`: 212 rows shuffled (seed 42) into three overlapping chunks, the
last imported through a fresh application instance; snapshot digest equals an independent `as_of` over the
raw rows; the DELETE tombstone removes 2025-05-01. Mutant (snapshot SQL without `value IS NOT NULL`) fails.
Gate: exit 0, 89 passed.

**Defects found and fixed during verification**
1. Login race: FastAPI 0.168 yield-dependency teardown ran after the response, so the session commit
   raced the next request (browser got 401). Fixed with `Depends(db, scope="function")`.
2. SSE stream did blocking DB I/O inside an `async` generator and wedged the event loop (even `/ready`
   hung). Rewritten as a sync generator (threadpool) with a read-only session check; curl shows `/me`
   in 27–67 ms while a stream is open; resume test added.
3. Bash scripts used `ls a b | head` under `pipefail`, failing on Windows venv layout. Fixed.
4. Axe: scrollable log and table containers were not keyboard-focusable. Fixed with labelled focusable regions.

# 2026-12-26

Same machine, with 0.4 to 2 GB of free memory. Test files were run one per process, each with its own database.

## Backend tests

Lint, format and types are clean (97 source files). All files below passed, one by one, on this date.

| File | Tests | File | Tests |
|---|---|---|---|
| test_api | 12 | test_uploads | 18 |
| test_governance | 3 | test_admin | 6 |
| test_laboratory | 8 | test_sessions | 6 |
| test_observability | 3 | test_row_security | 18 |
| test_replay | 1 | test_oidc | 13 |
| test_restore | 2 | test_kafka (real Redpanda) | 7 |
| test_rollback | 2 | test_janus | 16 |
| test_model_jobs | 2 | test_forecasting | 37 |
| test_worker | 4 | test_ensemble_scenarios | 5 |
| test_adaptation | 4 | test_optimization | 31 |
| test_ingestion_api | 5 | test_experiments | 5 |
| test_failures | 5 | test_model_contracts | 28 |
| test_partitions | 1 | test_contracts | 2 |
| test_allocation | 20 | test_ingestion | 9 |
| test_revisions | 7 | test_invariants | 5 |

Column mapping, the import lock and the worker counters came after some of these runs. The files they touch
(api, uploads, ingestion, ingestion_api, replay, failures, contracts, kafka twice) were run again afterwards and pass.

Running all files in one process, as `scripts/test.sh` does, first failed with 12 failures and 7 errors, because files
shared one database. Every file now gets a fresh copy. The next complete run gave 277 passed, 1 failed, 7 skipped (Kafka,
broker off) in 4 min 58 s. The failure was the restore test: the shell lacked the name of the temporary Compose project.
With it set, that file passes, and so do the frontend steps, which were then run separately. So every check passed, but
not in one uninterrupted run.

## Browser tests

`scripts/e2e.sh` against a disposable database: 18 passed, 2 skipped by design (journeys that change state run once,
on desktop). They cover the main workflow, governance, confirming an old sign-in, mapping an upload with other column
names, isolation between workspaces, axe in both themes, keyboard use and 320 px. 32 screenshots were captured again; the mapping form was added
afterwards and is not in them. Before publication the computer name in the worker message was covered with a grey bar in the four
forecast screenshots. Nothing else in them was changed.

## Defects found and fixed

1. Misspelt request fields were ignored in silence. They now answer 422.
2. The same allocation could give different plans on a busy computer, because the solver stopped by wall clock. It now
   stops by a deterministic work limit and never returns a plan worse than the greedy one.
3. Runs created at the same instant could be skipped between pages of the run list.
4. A CSV with a very long cell caused a server error. It is now a recorded rejection.
5. Typed timestamps in Parquet got another digest than the same row in CSV, so a repeat counted as a conflict.
6. `start` announced "ready" even when the API never answered.
7. The Grafana port collided with another local project. It is now 3001.
8. Two imports adding the same new series at once crashed one of them. Imports of a workspace now take turns; the test
   fails without the lock.
9. A Kafka test sent a misspelt field and so compared snapshots at the wrong time. Fixed with the field name.
10. Bash `stop` could not end services started from PowerShell and left them running.
11. `setup.sh` stopped on a machine without an earlier install. Found by the clean installation.
12. The first failed job after a worker start was invisible to the alert, because its counter did not exist yet.

## Query plans

Disposable database with 37,248 observations and 20,000 runs.

| Query | Plan | Time |
|---|---|---|
| ledger of one series | bitmap index scan | 2.8 ms |
| run list, 20 rows | index scan on `ix_runs_list` | 1.0 ms |
| snapshot of a whole workspace | sequential scan and sort; it needs most rows | 89 ms |

## Studies

All synthetic. Numbers and caveats are in [docs/EVALUATION.md](docs/EVALUATION.md).

| Command | Observed |
|---|---|
| `chronos benchmark --profile local` | finished in 5,111 s, no failed fits, first look at the final period |
| `chronos drift-replay --profile local` | finished in 2,338 s |
| `chronos hierarchy --profile local` | finished |
| `python scripts/error_analysis.py` | finished |

`scripts/benchmark.sh --profile smoke` was rerun with the current settings: 5 min 9 s, no failed fits.

## Container image

`docker build -f infra/Dockerfile .` succeeded: 1.0 GB compressed. It runs as user 10001 with a read-only root file
system and no network. Trivy found no fixable HIGH or CRITICAL vulnerability apart from the accepted LightGBM entry in
[infra/trivyignore](infra/trivyignore), which expires on 2027-01-31.

## Operation

| Check | Observed |
|---|---|
| `start.ps1`, `start.sh`, `stop.sh` | API ready on 8000, worker metrics on 9101; both ports free after stop |
| `demo.sh`, `evaluate.ps1`, `train.sh` | finished against the running API; training produced a signed LightGBM candidate |
| Prometheus | API and worker targets up, six alert rules loaded without error; no alert was provoked |
| Grafana | dashboard provisioned; every query is valid. Panels for refusals, drift, solver and stream had no events to show |
| Jaeger | traces from the API and the worker. With Jaeger stopped the API keeps answering |
| `backup.sh`, `restore_test.sh` on the demo database | PASSED: 22,270 rows, 30 policies, 588 forecast values identical |
| `scripts/security.sh` | all eight checks pass: secrets, static rules, vulnerabilities, image definition, npm audit, SBOM, workflow lint, licences (133 runtime packages) |

## Clean installation

The source archive was unpacked into an empty directory with its own Compose project and database volume.

| Step | Observed |
|---|---|
| `setup.sh` | first run stopped (defect 11); after the fix it finished in 3 min 43 s from the lockfiles |
| `seed.sh`, `start.sh` | client built, application ready |
| `demo.sh` | import, forecast, plan and simulated outcome; plan of 125 portions met a demand of 244, loss 71,400 (simulated) |
| `reset_demo.sh` | finished |
| full test gate | as described under Backend tests |

The caches of uv and npm were warm, so a first installation downloads more and takes longer.
Not run: `reset_demo.ps1`, `train.ps1`, `evaluate.sh`, `benchmark.ps1` (all parse; they call the same commands).

# 2026-12-27: interface redesign

New tokens, typefaces, page frame, sign-in page and chart motion. The routes and the API did not change.

| Check | Observed |
|---|---|
| TypeScript, ESLint, Prettier, Vitest, Knip, production build | pass |
| Browser suite, fresh database | 19 passed, 13 skipped by design |
| Accessibility after the last spacing changes | 7 passed: axe in both themes on desktop and mobile, keyboard, 320 px |
| Backend suite, run beside the browser suite | 278 passed, 1 failed, 7 skipped (Kafka, broker off) |
| Runtime licences | 135 packages, none needs review; the two fonts are under the SIL Open Font License |

- The failure was `test_a_stopped_search_is_repeatable_and_never_worse_than_greedy`. Alone, its file passes (20 of 20). The
  computer was busy with training at the time, so the solver's repeatability under heavy load is UNVERIFIED.
- The first browser run failed twice. The new menu moved the start of keyboard navigation past the skip link; fixed.
- The other failure was an older backend defect: evidence containing `-0.0` got a digest that PostgreSQL could not
  reproduce, because JSONB drops the sign. Such a model could never be approved. The digest is now taken of the stored
  form, with a unit test. Versions trained earlier with this defect must be trained again.
- All 32 screenshots were captured again. The test replaces the computer name in the run log before each picture.

# 2026-12-27: second interface redesign (Bottle Green, Bone, Vermilion)

New palette, typefaces, landing page with sign-in, numbered menu and drawn status marks. Routes and the API did not change.

| Check | Observed |
|---|---|
| TypeScript, ESLint, Prettier, Vitest (2), Knip, production build | pass |
| Browser suite, fresh database | 21 passed, 13 skipped by design |
| Included in it: axe on every page in both themes, desktop and mobile; keyboard; 320 px; pause button | pass |
| Runtime licences | 136 packages, none needs review; the three fonts are under the SIL Open Font License |

- Fixed on the way: the Decision lab asked for a preview before its date was known and got a 422 on every load.
- The backend did not change, so its suite was not run again.
- 36 screenshots captured: the 32 from before and a sign-in page for each size and theme.
- The preferred fonts (Adore Sans, Citadel Script, Helvetica Now) are not installed here. How the pages look with them is
  UNVERIFIED.

# 2026-12-27: new palette (Vanilla Cream, Cherry Velvet, Sky Powder) and recorded tour

The layout of the second redesign stays; its colours are replaced everywhere, including the favicon and charts.

| Check | Observed |
|---|---|
| TypeScript, ESLint, Prettier, Vitest (2), Knip, production build | pass |
| Browser journeys on a fresh database, desktop | 10 passed, 2 skipped by design |
| Accessibility, desktop and mobile, both themes | 5 and 4 passed, 1 skipped by design |
| `scripts/demo_video.sh` | tour of 2 min 26 s, 7.2 MB, and the README preview |

- All 36 screenshots were captured again.
- The tour is a recording of the running application on synthetic data. The wait for training is cut, and the caption says so.
- Pictures and video show "worker" in place of the computer name. The frames that show the run log were checked by eye.

# 2026-12-27: Deep Teal, Mist Gray and gold, with a 3D model

New palette, soft corners, layered shadows and a three.js model on the sign-in page. Page structure and the API did not change.

| Check | Observed |
|---|---|
| TypeScript, ESLint, Prettier, Vitest (2), Knip, production build | pass |
| Browser journeys on a fresh database, desktop | 11 passed |
| Accessibility, desktop and mobile, both themes | 5 and 4 passed, 1 skipped by design |
| Included in it: the pause button and "reduce motion" stop the 3D model | pass |
| Runtime licences | 137 packages, none needs review; three.js is MIT |
| `npm audit`, runtime packages | 0 vulnerabilities |

- Accessibility was checked before the last change to the figures strip; only the 320 px check ran again after it.
- All 36 screenshots and the tour were made again. The Decision lab fix came after the
  screenshots and does not change how a page looks.
- Recording the tour exposed an older defect: when another forecast finished, the Decision lab switched to it, cleared the
  inputs, and a commit would have applied to that run. The page now keeps the run it opened with. A new browser test fails
  without the fix and passes with it. The desktop journeys then ran again on a fresh database.
- The model adds 138 kB compressed, on the sign-in page only. Its frame rate on weak graphics hardware is UNVERIFIED.
- The backend did not change, so its suite was not run again.

# 2026-12-27: new light interface, "the sky at 20:00"

New shell (glass sidebar, context bar, phone dock, footer), new sign-in page (navigation bar, two marquees, 3D sky, footer),
a dashboard on Data & quality, two fonts only (Peace Sans, Open Sauce One). The API did not change.

| Check | Observed |
|---|---|
| TypeScript, ESLint, Prettier, Vitest (2), Knip, production build | pass |
| Browser journeys on a fresh database, desktop | 11 passed |
| Accessibility, desktop and mobile, both themes, 320 px | 5 and 4 passed, 1 skipped by design |
| Pause button and "reduce motion" stop the 3D sky, on a real graphics card | pass |
| Runtime licences | 136 packages, none needs review; both fonts are under the SIL Open Font License |
| `npm audit`, runtime packages | 0 vulnerabilities |

- The first version of the 3D sky froze the sign-in page for 3.5 to 5.3 s. Its shaders now compile in the background and it is
  not drawn on a software renderer. Measured once each on this computer: the form accepts input after 0.4 s with a
  graphics card and 0.2 s without.
- A failed download of the 3D file used to blank the whole sign-in page. It is now ignored. This was checked once by blocking
  the file by hand; there is no automated test for it.
- Two older text errors were corrected: "71th percentile", and a calendar note that was wrong in the dark theme.
- After the last journeys only the size of the 3D sphere, a scroll offset, and the test files changed. After the scroll offset the keyboard
  and 320 px checks ran again and passed; the other suites were not repeated.
- All 36 screenshots, the tour and its preview were made again. The run log frames that were looked at show "worker" and
  not the computer name. The screenshots were taken before the last change to the sphere, except the four sign-in pages.
- Only Chromium was tested. Firefox and Safari are UNVERIFIED.
- The backend did not change, so its suite was not run again.
- Correction, 2026-12-29: the TypeScript "pass" above came from a command that checked no files. `npm run typecheck` then
  found one error, in `Login.tsx`. It is fixed, and the browser test files are now type checked too (`tsconfig.e2e.json`).
  Type check, ESLint, Prettier, Vitest (2), Knip and the build pass; the browser suites were not run again.

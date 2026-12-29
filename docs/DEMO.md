# Demo script

A recorded tour is in [demo/chronos-x-tour.mp4](demo/chronos-x-tour.mp4). `scripts/demo_video.sh` records it again from the
running application. The script below is for showing the application yourself.

Everything on screen is SYNTHETIC. Say so first. Prepare once: `scripts/start.sh`, `scripts/seed.sh`, and one finished
forecast, so that nobody watches a progress bar. Accounts are in `data/demo_credentials.json`.

## 90 seconds

| Time | Show | Say |
|---|---|---|
| 0:00 | Overview | "A hotel must decide tonight how many breakfasts to prepare tomorrow. Too few and guests go hungry, too many and food is wasted." |
| 0:15 | Series explorer, move the as-of date across a correction | "The system keeps every version of every report. A forecast can only see what was known that evening, so its test scores are honest." |
| 0:35 | Forecast studio, leaderboard, then the fan chart | "The simple weekly rule competes with every model. The band is where demand usually lands, and we show how often it really did." |
| 0:55 | Decision lab, change the shortage cost until the choice flips | "The best quantity depends on what a mistake costs. When a missing breakfast costs more than a wasted one, we prepare above the middle forecast." |
| 1:15 | Drift page and Registry | "When demand changes, the system notices and trains a replacement. A second person must approve it." |

## Five minutes

1. **Pick a hotel (0:30).** Sign in as the Northwind analyst. Overview: accepted and quarantined rows, with reasons.
2. **Replay a late correction (0:45).** Series explorer. Set the as-of time before and after a correction. The value
   changes; the snapshot taken earlier keeps its digest.
3. **Baseline against the best model (0:45).** Backtests: sort by weighted interval score, open one model, show the
   raw errors behind the average. Point at observed coverage next to nominal coverage.
4. **Forecast interval (0:30).** Forecast studio: compare raw and calibrated bands.
5. **Cost reversal (0:30).** Decision lab: raise the shortage cost until a different policy ranks first.
6. **Less capacity (0:30).** Reduce the shared capacity, solve again. Set a minimum that cannot be met: the answer
   names the constraint that causes it.
7. **Reality arrives (0:30).** Commit the plan, advance a simulated day, read the realised waste or shortage. It may
   be a bad day. Leave it on the screen.
8. **A changed regime (0:45).** As the engineer: Drift, run monitoring, then train a challenger. As the reviewer:
   Registry, read the evidence. If the challenger is rejected or held, that is the point of the gate.
9. **Revoke a right (0:15).** As the administrator: Settings, remove export from the analyst. The analyst's next
   download is denied, and Audit shows the denial.

Two accounts at once need two browser profiles, because the session is a cookie.

## Questions you will get

- *Is this real data?* No. The generator is in the repository, with its hidden demand, so decisions can be scored.
- *Does it save money?* Unknown. Simulated losses are compared under illustrative costs. No business has used it.
- *Why not one big model?* The evaluation page shows where the extra effort paid and where it did not.

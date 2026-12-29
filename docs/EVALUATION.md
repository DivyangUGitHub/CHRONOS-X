# Evaluation

All data is **synthetic**: two workspaces of 12 hotels, 1,460 days, seed 42. Raw results are in
[benchmarks/local-benchmark.json](benchmarks/local-benchmark.json). Nothing here says how a model would do on real
demand.

## Short answers

| Question set before the test | Answer |
|---|---|
| Does the ensemble beat the weekly baseline? | **Yes.** At 7 days its score is 24% better (95% interval 20% to 28%). |
| Does it beat the best single model picked on validation? | **Yes.** It beat LightGBM. But ETS, which validation ranked third, beat the ensemble. |
| Does calibration repair coverage? | **Not for the chosen model.** 80% intervals held 73.5% of days before and 73.0% after. It helped LightGBM (62% to 68%). |
| Do cost-aware plans lose less? | **Only where demand was stable.** 6% less there; no detectable gain where demand changed. |

## How it was tested

1. Validation picks the model: four evenings, 28 days apart.
2. Calibration fits the interval widths: eight later evenings.
3. The last 180 days are scored once with both frozen. Labels of each step end before the next step starts.

The score is the weighted interval score divided by the error of a seasonal-naive forecast in the training window.
Lower is better. Intervals come from a moving-block bootstrap over evenings, keeping all hotels of an evening
together. The rules are in [protocol.yaml](../configs/protocol.yaml), and every look at the final period is logged in
[holdout_log.jsonl](benchmarks/holdout_log.jsonl). This was the first look for this protocol.

The protocol was cut down for CPU time before that look: four model families instead of all, refits at 7 days only,
one seed, no tuning.

## Final period, parameters frozen

| Model | 7 days | against baseline | 80% coverage | 30 days | 90 days |
|---|---|---|---|---|---|
| ETS | 0.426 | −28% (−31 to −25) | 82% | 0.429 | 0.453 |
| **Weighted ensemble (chosen)** | **0.446** | **−24% (−28 to −20)** | **74%** | **0.450** | **0.480** |
| Random forest | 0.489 | −17% (−22 to −12) | 67% | 0.519 | 0.567 |
| LightGBM | 0.489 | −17% (−23 to −11) | 62% | 0.497 | 0.519 |
| Seasonal naive | 0.590 | baseline | 82% | 0.654 | 0.813 |

There are 24 hotels and 25 evenings at 7 days. **The 30 and 90 day columns are only indicative**: they contain four
independent blocks and one, below the minimum of five. The compact LSTM ran on 4 hotels only (0.503, −13%), so its row
is not comparable. 570 of 4,200 hotel-days were excluded because the hotel sold out or sent no report.

Refitting every 28 days moved the ensemble from 0.446 to 0.430 and LightGBM from 0.489 to 0.454. ETS barely changed.

## Why ETS won

This part was done afterwards. It explains the result and was not used to choose anything
([script](../scripts/error_analysis.py), [numbers](benchmarks/local-error-analysis.json)). Losses are relative to the
baseline.

| Meridian hotels | Before the level change | After it |
|---|---|---|
| LightGBM | **0.57** | 1.17, forecasts 20% too low |
| Weighted ensemble | 0.58 | 0.97, forecasts 14% too low |
| ETS | 0.63 | **0.81**, forecasts 5% too low |

Demand in Meridian rose 25% inside the final period. A tree cannot predict above the values it was trained on. ETS
updates its level every day even with frozen parameters. At the Lakeside hotels, where nothing changed, the ensemble
was the best model, slightly ahead of ETS.

The same event explains the coverage. In Meridian the ensemble's 80% intervals held 81% of days before the change and
56% after. Interval widths learned from quiet months cannot foresee a jump. Calibration is not a substitute for
noticing the change.

## Decisions

Illustrative costs: 6.00 per missing portion, 2.50 per wasted one, one kitchen for 12 hotels, 50 days per workspace.
The fixed rule prepares 110% of the recent average for that weekday.

| Policy | Meridian, demand changed | Lakeside, stable |
|---|---|---|
| Ensemble with the exact solver | +1% (−3% to +6%) | **−6% (−9% to −3%)** |
| Ensemble, best quantity per hotel | +1% (−3% to +6%) | −6% (−9% to −3%) |
| Ensemble, middle forecast | +24% | +5% |
| Seasonal naive, middle forecast | +22% | +35% |

Percentages are simulated loss against the fixed rule. Three lessons:

- Preparing the middle forecast is worse than a simple rule of thumb, because a missing portion costs more.
- The solver adds almost nothing over the simple quantile when the kitchen limit is the only constraint.
- When the forecast is too low after a change, a cost-aware policy inherits that error.

## Noticing the change and adapting

The replay walks through the final period day by day. Only labels already visible that evening may trigger an alarm or
a refit ([numbers](benchmarks/local-drift.json)).

- Meridian changed on 14 September 2025. The detector raised its alarm on day 5, with no false alarm in 123 days.
- Lakeside did not change. It raised no alarm in 123 days.

| Meridian, one day ahead | Before | After | Lost on the old regime |
|---|---|---|---|
| LightGBM, never updated | 0.38 | 0.74 | none |
| LightGBM, refit every month | 0.38 | 0.64 | none |
| LightGBM, refit on alarm, all data | 0.38 | 0.65 | none |
| LightGBM, refit on alarm, last 120 days | 0.38 | 0.68 | +0.18 |
| LSTM on 2 hotels, never updated | 0.40 | 0.82 | none |
| LSTM on 2 hotels, replay training on alarm | 0.40 | 0.62 | none |

Loss is the score above, lower is better; no intervals were computed, so close rows are ties. Updating on an alarm did
as well as the calendar with four refits instead of six, but not better. Training only on recent data was worse on
both counts: higher loss after the change, and it forgot the old pattern. No tree strategy came back to within 10%
of its earlier loss before the period ended. The LSTM with replay did, after 73 days. The LSTM rows cover 2 hotels and
cannot be compared with the tree rows. Refit times in the file are not usable: the laptop slept during one sweep.

## Totals that add up

Forecasts made separately for the region and the whole group disagree with the sum of the hotels by about 3%. Two ways
to make them agree, with LightGBM at 7 days over 25 evenings ([numbers](benchmarks/local-hierarchy.json)). The figure
is the scaled absolute error, lower is better; brackets are the 95% interval of the difference from adding up hotels.

| | Meridian, demand changed | Lakeside, stable |
|---|---|---|
| Group total: add up hotels | 2.58 | 0.69 |
| Group total: MinT reconciliation | **2.34** (−0.29 to −0.18) | 0.71 (−0.01 to +0.04) |
| Group total: separate forecast, does not add up | 2.30 (−0.36 to −0.20) | 0.78 (+0.03 to +0.15) |
| Single hotels: add up hotels | 1.19 | 0.74 |
| Single hotels: MinT | **1.14** (−0.06 to −0.04) | 0.75 (+0.00 to +0.01) |

MinT helped at every level where demand changed and made no useful difference where it did not. The application adds up
hotels, because that keeps whole demand paths for the kitchen plan. MinT stays available as a function.

## Limits

- One synthetic world and one seed. The generator uses weekly and yearly patterns, which suits these models.
- Test evenings overlap in time with one large event, so the results depend on when it happened.
- Timings were taken while other programs used the machine; do not compare models by them.
- The code was edited while this run was in progress. The source digest in the result file is not exactly the code
  that ran. No forecasting or scoring code changed; the allocation solver's stopping rule did.
